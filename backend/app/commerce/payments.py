"""The one place marketplace and subscription money moves.

A charge is a single balanced journal entry on the existing ledger:

    debit   customer wallet (IB or LB)          amount
    credit  merchant payable (merchant:<id>:CCY) amount − fee
    credit  SYS_REVENUE_MARKETPLACE / SYS_REVENUE_SUBSCRIPTION_FEES   fee

The fee comes from the admin's fee rules (`marketplace_sale` / `subscription_charge`); no rule = no fee.
It is paid by the merchant out of the sale, so the customer pays exactly the listed price. A refund is
the compensating entry (`posting.reverse`): the customer gets the full amount back, the merchant and
the fee revenue give back their parts. Nothing is ever edited or deleted.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.commerce import MarketplaceOrder
from app.models.enums import MerchantTransactionStatus, MerchantTransactionType, TransactionType
from app.models.merchant import Merchant, MerchantTransaction
from app.models.user import User
from app.models.wallet import Transaction, WalletCard
from app.network import fees

REVENUE = {"marketplace_sale": "SYS_REVENUE_MARKETPLACE", "subscription_charge": "SYS_REVENUE_SUBSCRIPTION_FEES"}


@dataclass
class Charge:
    entry_id: object
    entry_reference: str
    fee: Decimal
    fee_rule_id: str | None
    fee_breakdown: dict


def new_reference(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(5).upper()}"


async def own_wallet(db: AsyncSession, user: User, wallet_id, currency: str) -> WalletCard:
    """The customer's own IB/LB wallet in the price's currency (no FX at checkout)."""
    import uuid

    try:
        wid = uuid.UUID(str(wallet_id))
    except ValueError:
        raise ApiError("Choose a wallet to pay from") from None
    card = (await db.execute(select(WalletCard).where(WalletCard.id == wid, WalletCard.user_id == user.id))).scalar_one_or_none()
    if card is None:
        raise ApiError("Wallet not found", status_code=404)
    if card.currency != currency:
        raise ApiError(f"This price is in {currency}. Pay from your {currency} wallet.")
    if card.frozen or card.blocked or card.flagged:
        raise ApiError("This wallet is restricted", status_code=403)
    return card


async def charge(db: AsyncSession, *, customer: User, wallet: WalletCard, merchant: Merchant, amount: Decimal,
                 currency: str, product: str, kind: str, description: str, title: str, details: dict) -> Charge:
    """Move the money (raises ApiError on insufficient balance — the caller decides what that means)."""
    from app.services.merchant_service import require_can_transact

    require_can_transact(merchant)
    if customer.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    fee = await fees.compute(db, product, amount, currency=currency, country=merchant.country_code,
                             merchant_category=merchant.business_category, customer_type="personal")
    if fee.fee > amount:
        raise ApiError("The fee rule for this sale is larger than the price; an admin must fix it", status_code=409)
    entry = await posting.post(
        db, kind=kind, description=description,
        legs=[
            posting.debit(await ledger_accounts.wallet_account(db, wallet), amount),
            posting.credit(await ledger_accounts.merchant_account(db, merchant, currency), amount - fee.fee),
            posting.credit(await chart.sys_account(db, REVENUE[product], currency), fee.fee),
        ],
        details={**details, "merchant_id": str(merchant.id), "payer_card_id": str(wallet.id),
                 "sender_id": str(customer.id), "fee": str(fee.fee), "fee_breakdown": fee.breakdown},
        insufficient_message=f"Not enough money in your {currency} wallet",
    )
    db.add(Transaction(user_id=customer.id, card_id=wallet.id, title=title, category="marketplace",
                       amount=amount, type=TransactionType.DEBIT, icon="bag"))
    db.add(MerchantTransaction(
        merchant_id=merchant.id, payer_id=customer.id, payer_name=customer.name or "BukkaPay customer",
        amount=amount, type=MerchantTransactionType.PAYMENT, status=MerchantTransactionStatus.COMPLETED,
        reference=details.get("order_reference")))
    from app.network import compliance

    await compliance.evaluate(db, user=customer, amount=amount, currency=currency, kind=kind,
                              reference=entry.reference)
    await db.flush()
    return Charge(entry.id, entry.reference, fee.fee, fee.rule_id, fee.breakdown)


def _fee_share(fee: Decimal, amount: Decimal, refunded: Decimal) -> Decimal:
    """BukkaPay's fee returned for refunds totalling `refunded`, rounded so that partial refunds add up
    exactly to the whole fee when the order is fully refunded."""
    from decimal import ROUND_HALF_UP

    return (fee * refunded / amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def refund(db: AsyncSession, order: MarketplaceOrder, *, reason: str, amount: Decimal | None = None) -> Decimal:
    """Refund `amount` (default: everything not yet refunded) as a new balanced entry: the customer's wallet
    gets it back; the merchant returns its share and BukkaPay returns the matching part of its fee.
    The merchant's balance must cover its share. Returns the amount refunded."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    # Lock the order and re-read it: two refunds at once (dashboard + API, a retry with a new key, a refund request
    # being decided) must not both see the full amount as refundable and pay it back twice.
    order = (await db.execute(select(MarketplaceOrder).where(MarketplaceOrder.id == order.id).with_for_update()
                              .execution_options(populate_existing=True))).scalar_one()
    if order.status != "paid" or order.journal_entry_id is None:
        raise ApiError(f"This order is {order.status}; only paid orders can be refunded")
    already = order.refunded_amount or Decimal("0.00")
    remaining = order.amount - already
    x = remaining if amount is None else posting.parse_amount(str(amount), field="refund amount")
    if x <= 0 or x > remaining:
        raise ApiError(f"You can refund up to {order.currency} {remaining:.2f}")
    fee_part = _fee_share(order.fee, order.amount, already + x) - _fee_share(order.fee, order.amount, already)
    merchant = await db.get(Merchant, order.merchant_id)
    from app.models.wallet import WalletCard

    wallet = await db.get(WalletCard, order.wallet_id)
    product = "subscription_charge" if order.subscription_id else "marketplace_sale"
    try:
        entry = await posting.post(
            db, kind="marketplace_refund", description=f"Refund of order {order.reference}: {reason[:120]}",
            legs=[posting.debit(await ledger_accounts.merchant_account(db, merchant, order.currency), x - fee_part),
                  posting.debit(await chart.sys_account(db, REVENUE[product], order.currency), fee_part),
                  posting.credit(await ledger_accounts.wallet_account(db, wallet), x)],
            details={"order_id": str(order.id), "order_reference": order.reference, "refund": str(x),
                     "fee_returned": str(fee_part), "merchant_id": str(order.merchant_id)},
            insufficient_message="The merchant balance can't cover this refund right now")
    except posting.InsufficientFunds as e:
        raise ApiError("The merchant balance can't cover this refund right now", status_code=409) from e
    order.refunded_amount = already + x
    order.refund_entry_id, order.refunded_at, order.refund_reason = entry.id, datetime.now(UTC), reason[:500]
    if order.refunded_amount == order.amount:
        order.status = "refunded"
    db.add(Transaction(user_id=order.customer_id, card_id=order.wallet_id, title=f"Refund {order.reference}",
                       category="marketplace", amount=x, type=TransactionType.CREDIT, icon="refresh"))
    db.add(MerchantTransaction(
        merchant_id=order.merchant_id, payer_id=order.customer_id, payer_name="Refund", amount=x,
        type=MerchantTransactionType.REFUND, status=MerchantTransactionStatus.COMPLETED, reference=order.reference))
    await db.flush()
    return x
