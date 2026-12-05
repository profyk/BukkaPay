"""Merchant payouts through Yellow Card (the local rail that replaced Stitch).

Withdraw: merchant wallet -> payout holds (amount + fee) under the merchant's
row lock, then Yellow Card is instructed to pay the saved bank account. The
SEND.* webhook settles it (fee -> withdrawal-fee revenue, holds -> Yellow
Card float) or returns the money to the merchant if the payout failed.
Idempotent: a payout settles or returns exactly once (status guard under lock).
"""

from __future__ import annotations

import secrets
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.integrations import yellowcard as yc
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.enums import MerchantTransactionStatus, MerchantTransactionType, NotificationType
from app.models.merchant import Merchant, MerchantTransaction
from app.network import banking

PROVIDER = "yellowcard"
PREFIX = "MWD-"


async def available(db: AsyncSession, merchant: Merchant) -> bool:
    country = (merchant.country_code or "").upper()
    try:
        await banking.require_live(db, provider=PROVIDER, country=country, capability="payout_bank",
                                   currency=merchant.settlement_currency)
    except ApiError:
        return False
    return yc.is_available()


async def bank_options(country: str) -> list[dict]:
    nets = await yc.Client().networks(country.upper())
    return [{"id": str(n["id"]), "name": n["name"]} for n in nets
            if n.get("channelType", "bank") == "bank" and n.get("status", "active") == "active"]


async def withdraw(db: AsyncSession, merchant: Merchant, user_id, *, amount: Decimal, fee: Decimal) -> dict:
    ccy, country = merchant.settlement_currency, (merchant.country_code or "").upper()
    if not merchant.bank_id or not merchant.account_number or not merchant.account_holder:
        raise ApiError("Set up your banking details in Settings before withdrawing")
    total = amount + fee
    reference = PREFIX + secrets.token_hex(5).upper()
    hold = await posting.post(
        db, kind="merchant_withdrawal", description=f"Merchant payout {reference}",
        legs=[posting.debit(await ledger_accounts.merchant_account(db, merchant), total),
              posting.credit(await chart.sys_account(db, "SYS_PAYOUT_HOLD", ccy), total)],
        details={"merchant_id": str(merchant.id), "reference": reference, "fee": str(fee), "rail": PROVIDER},
        insufficient_message=f"Insufficient balance. Available: {merchant.wallet_balance:.2f}",
    )
    payout = MerchantTransaction(merchant_id=merchant.id, amount=amount, type=MerchantTransactionType.WITHDRAWAL,
                                 status=MerchantTransactionStatus.PENDING, reference=reference)
    db.add(payout)
    await db.flush()
    try:
        await yc.Client().submit_payment(
            sequence_id=reference, country=country, currency=ccy, local_amount=amount, channel_type="bank",
            channel_id=None,
            destination={"accountType": "bank", "accountNumber": merchant.account_number,
                         "accountName": merchant.account_holder, "networkId": merchant.bank_id,
                         "accountBank": merchant.bank_name or ""},
            sender={"name": merchant.business_name, "country": country, "phone": merchant.business_phone or "",
                    "email": merchant.business_email or ""}, reason="other")
    except yc.YellowCardUncertain:
        # Outcome unknown: keep the hold and the PENDING payout; Yellow Card's webhook settles it either way.
        await _notify(db, merchant, "Payout processing",
                      f"We're waiting for the bank's confirmation of your {ccy} {amount:.2f} payout.")
        await db.refresh(merchant)
        return {"success": True, "message": "Payout submitted; waiting for the bank's confirmation.",
                "reference": reference, "newBalance": f"{merchant.wallet_balance:.2f}", "amount": f"{amount:.2f}",
                "currency": ccy, "fee": f"{fee:.2f}", "status": "processing", "disbursementId": None}
    except (yc.YellowCardError, yc.YellowCardUnavailable) as e:
        await posting.reverse(db, hold, description=f"Merchant payout {reference} refused by Yellow Card")
        payout.status = MerchantTransactionStatus.FAILED
        await db.flush()
        raise ApiError("The payout was refused. Check your bank details in Settings; your balance is restored.",
                       status_code=502) from e
    await _notify(db, merchant, "Payout on its way",
                  f"{ccy} {amount:.2f} to {merchant.bank_name or 'your bank'} ••{(merchant.account_number or '')[-4:]}.")
    await db.refresh(merchant)
    return {"success": True, "message": "Payout submitted. It usually arrives the same day.", "reference": reference,
            "newBalance": f"{merchant.wallet_balance:.2f}", "amount": f"{amount:.2f}", "currency": ccy,
            "fee": f"{fee:.2f}", "status": "processing", "disbursementId": None}


async def _notify(db: AsyncSession, merchant: Merchant, title: str, message: str) -> None:
    from app.services import notification_service

    await notification_service.create_notification(db, merchant.user_id, NotificationType.INFO, title, message,
                                                    related_id=str(merchant.id), related_type="merchant")


async def apply_event(db: AsyncSession, sequence_id: str, status: str, usd_cost: Decimal | None) -> str | None:
    """Settle or return a merchant payout from a Yellow Card SEND.* webhook. None = not a merchant payout."""
    if not sequence_id.startswith(PREFIX):
        return None
    payout = (await db.execute(select(MerchantTransaction).where(
        MerchantTransaction.reference == sequence_id, MerchantTransaction.type == MerchantTransactionType.WITHDRAWAL)
        .with_for_update())).scalar_one_or_none()
    if payout is None:
        return "unknown_merchant_payout"
    if payout.status != MerchantTransactionStatus.PENDING or status not in ("complete", "failed"):
        return "pending" if status not in ("complete", "failed") else "already_settled"
    merchant = await db.get(Merchant, payout.merchant_id)
    ccy = merchant.settlement_currency
    from app.models.ledger import JournalEntry

    hold = (await db.execute(select(JournalEntry).where(JournalEntry.kind == "merchant_withdrawal",
                                                        JournalEntry.details["reference"].astext == sequence_id))
            ).scalar_one()
    fee = Decimal(str(hold.details.get("fee") or "0"))
    if status == "complete":
        legs = [posting.debit(await chart.sys_account(db, "SYS_PAYOUT_HOLD", ccy), payout.amount + fee)]
        if fee > 0:
            legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_WITHDRAWAL_FEES", ccy), fee))
        if ccy == "USD" or usd_cost is None:
            legs.append(posting.credit(await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", ccy), payout.amount))
        else:  # Yellow Card pays local currency out of our USD balance
            usd = usd_cost.quantize(Decimal("0.01"))
            legs += [posting.credit(await chart.sys_account(db, "SYS_FX_POOL", ccy), payout.amount),
                     posting.debit(await chart.sys_account(db, "SYS_FX_POOL", "USD"), usd),
                     posting.credit(await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", "USD"), usd)]
        await posting.post(db, kind="merchant_withdrawal_paid", description=f"Merchant payout {sequence_id} paid",
                           legs=legs, details={"reference": sequence_id})
        payout.status = MerchantTransactionStatus.COMPLETED
        await _notify(db, merchant, "Payout paid", f"{ccy} {payout.amount:.2f} reached your bank account.")
        return "merchant_payout_completed"
    await posting.reverse(db, hold, description=f"Merchant payout {sequence_id} failed: returned")
    payout.status = MerchantTransactionStatus.FAILED
    await _notify(db, merchant, "Payout returned",
                  f"Your payout of {ccy} {payout.amount:.2f} couldn't be paid, so it's back in your balance.")
    return "merchant_payout_failed"


# ─── Float top-up (cash agents and merchants add money by bank deposit) ─────

TOPUP_PREFIX = "MTU-"


async def start_float_topup(db: AsyncSession, merchant: Merchant, *, amount: Decimal) -> dict:
    """A bank deposit (Instant EFT / bank transfer) into the business balance via Yellow Card."""
    from app.core.config import get_settings

    ccy, country = merchant.settlement_currency, (merchant.country_code or "").upper()
    try:
        await banking.require_live(db, provider=PROVIDER, country=country, capability="collect_bank", currency=ccy)
    except ApiError as e:
        raise ApiError("Bank deposits into your business balance are switching on soon", status_code=503) from e
    if amount < Decimal("50"):
        raise ApiError(f"The minimum deposit is {ccy} 50.00")
    reference = TOPUP_PREFIX + secrets.token_hex(5).upper()
    try:
        result = await yc.Client().submit_collection(
            sequence_id=reference, country=country, currency=ccy, local_amount=amount, channel_type="bank",
            channel_id=None, customer_uid=str(merchant.id), source={"accountType": "bank"},
            redirect_url=get_settings().yellowcard_redirect_url if country == "ZA" else None)
    except yc.YellowCardUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    except yc.YellowCardError as e:
        raise ApiError(f"Yellow Card couldn't start the deposit: {e}", status_code=502) from e
    db.add(MerchantTransaction(merchant_id=merchant.id, amount=amount, type=MerchantTransactionType.DEPOSIT,
                               status=MerchantTransactionStatus.PENDING, reference=reference))
    await db.flush()
    return {"reference": reference, "amount": f"{amount:.2f}", "currency": ccy, "status": "pending",
            "redirectUrl": result.get("redirectUrl"), "bankInfo": result.get("bankInfo")}


async def apply_topup_event(db: AsyncSession, sequence_id: str, status: str) -> str | None:
    """Credit (or fail) a float top-up from a Yellow Card RECEIVE.* webhook. None = not a float top-up."""
    if not sequence_id.startswith(TOPUP_PREFIX):
        return None
    tx = (await db.execute(select(MerchantTransaction).where(
        MerchantTransaction.reference == sequence_id, MerchantTransaction.type == MerchantTransactionType.DEPOSIT)
        .with_for_update())).scalar_one_or_none()
    if tx is None:
        return "unknown_float_topup"
    if tx.status != MerchantTransactionStatus.PENDING or status not in ("complete", "failed"):
        return "pending" if status not in ("complete", "failed") else "already_settled"
    merchant = await db.get(Merchant, tx.merchant_id)
    if status == "failed":
        tx.status = MerchantTransactionStatus.FAILED
        await _notify(db, merchant, "Deposit didn't go through", f"Your {merchant.settlement_currency} "
                      f"{tx.amount:.2f} deposit failed. No money was taken by BukkaPay.")
        return "float_topup_failed"
    ccy = merchant.settlement_currency
    # Local money now sits in our Yellow Card custody; the business balance is credited 1:1.
    await posting.post(db, kind="merchant_float_topup", description=f"Business balance deposit {sequence_id}",
                       legs=[posting.debit(await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", ccy), tx.amount),
                             posting.credit(await ledger_accounts.merchant_account(db, merchant, ccy), tx.amount)],
                       details={"reference": sequence_id, "merchant_id": str(merchant.id)})
    tx.status = MerchantTransactionStatus.COMPLETED
    await _notify(db, merchant, "Money added to your business balance", f"{ccy} {tx.amount:.2f} is ready to use.")
    return "float_topup_completed"
