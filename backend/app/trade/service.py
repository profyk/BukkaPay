"""AfCFTA trade: invoices, instant supplier payments and escrow.

Ledger recipes (each currency balances on its own):

  pay instant   Dr buyer wallet  total          Cr merchant (total − fee) + SYS_REVENUE_MERCHANT_FEES (fee)
  fund escrow   Dr buyer wallet  total          Cr SYS_TRADE_ESCROW_<CCY> total
  release       Dr SYS_TRADE_ESCROW  amount     Cr merchant (amount − fee) + SYS_REVENUE_ESCROW_FEES (fee)
  refund        Dr SYS_TRADE_ESCROW  amount     Cr buyer wallet (invoice currency)

A buyer paying from a wallet in another currency goes through the FX pools
first (app.services.swap_service.fx_legs), in the same journal entry.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.merchant import Merchant
from app.models.trade import EscrowContract, EscrowEvent, TradeInvoice, TradeInvoiceItem
from app.models.user import User
from app.models.wallet import WalletCard
from app.network import fees
from app.trade import receipts

CENT = Decimal("0.01")
FOUR = Decimal("0.0001")
ESCROW_DEFAULT_RATE = Decimal("0.0100")      # 1.0% when no fee rule is configured
ESCROW_MIN_RATE, ESCROW_MAX_RATE = Decimal("0.0100"), Decimal("0.0150")
AUTO_RELEASE_DAYS = 14
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _ref(prefix: str) -> str:
    return prefix + "-" + "".join(secrets.choice(_ALPHABET) for _ in range(8))


def _d(v, field: str, places: Decimal = CENT) -> Decimal:
    try:
        d = Decimal(str(v))
    except Exception as e:
        raise ApiError(f"{field} must be a number") from e
    if not d.is_finite():
        raise ApiError(f"{field} must be a number")
    return d.quantize(places, rounding=ROUND_HALF_UP)


# ─── invoices ───────────────────────────────────────────────────────────────


async def find_buyer(db: AsyncSession, handle: str | None) -> User | None:
    """A personal BukkaPay customer by @username, email, phone or wallet ID (None if blank)."""
    from sqlalchemy import func, or_

    h = (handle or "").strip()
    if not h:
        return None
    h = h[1:] if h.startswith("@") else h
    digits = "".join(ch for ch in h if ch.isdigit())
    conds = [func.lower(User.username) == h.lower(), func.lower(User.email) == h.lower(), User.wallet_id == h]
    if len(digits) >= 9:
        conds.append(User.phone.like(f"%{digits[-9:]}"))
    rows = (await db.execute(select(User).where(or_(*conds), User.deleted_at.is_(None)))).scalars().all()
    personal = [u for u in rows if str(getattr(u.account_type, "value", u.account_type) or "personal") == "personal"]
    if len(personal) != 1:
        raise ApiError("No single BukkaPay customer matches that username, email or phone. Check it with your buyer.",
                       status_code=404)
    return personal[0]


async def _notify(db: AsyncSession, user_id, title: str, message: str, *, related_type: str, related_id: str,
                  kind: str = "info") -> None:
    from app.models.enums import NotificationType
    from app.services import notification_service

    if user_id is None:
        return
    await notification_service.create_notification(
        db, user_id, {"success": NotificationType.SUCCESS, "warning": NotificationType.WARNING}.get(kind, NotificationType.INFO),
        title, message, related_id=related_id, related_type=related_type)


def _money(ccy: str, v) -> str:
    return f"{ccy} {Decimal(v):,.2f}"


async def create_invoice(db: AsyncSession, merchant: Merchant, *, created_by: uuid.UUID, buyer_name: str,
                         currency: str, items: list[dict], tax_total="0", buyer_email: str | None = None,
                         buyer_phone: str | None = None, buyer_country: str | None = None,
                         payment_mode: str = "either", incoterm: str | None = None, notes: str | None = None,
                         due_days: int | None = None, expires_days: int = 30, buyer_handle: str | None = None
                         ) -> TradeInvoice:
    from app.reference import currencies
    from app.services.merchant_service import require_can_transact

    require_can_transact(merchant)
    currency = (currency or "").upper()
    await currencies.require_wallet_currency(db, currency)
    if payment_mode not in ("instant", "escrow", "either"):
        raise ApiError("payment_mode must be instant, escrow or either")
    buyer = await find_buyer(db, buyer_handle)
    if buyer is not None and buyer.id == merchant.user_id:
        raise ApiError("You can't invoice your own account")
    if buyer is not None and not buyer_name.strip():
        buyer_name = buyer.name or buyer.username or "Customer"
    if not buyer_name.strip():
        raise ApiError("Enter the buyer's name")
    if not 1 <= len(items) <= 100:
        raise ApiError("An invoice needs between 1 and 100 items")
    lines, subtotal = [], Decimal("0.00")
    for i, it in enumerate(items, start=1):
        qty = _d(it.get("quantity"), f"Item {i} quantity", FOUR)
        price = _d(it.get("unitPrice", it.get("unit_price")), f"Item {i} unit price", FOUR)
        desc = (it.get("description") or "").strip()
        if not desc or qty <= 0 or price < 0:
            raise ApiError(f"Item {i}: a description, a quantity above 0 and a price are required")
        total = (qty * price).quantize(CENT, rounding=ROUND_HALF_UP)
        subtotal += total
        lines.append(TradeInvoiceItem(line_no=i, description=desc[:300], hs_code=(it.get("hsCode") or None),
                                      origin_country=(it.get("originCountry") or None), quantity=qty,
                                      unit=(it.get("unit") or None), unit_price=price, line_total=total))
    tax = _d(tax_total or "0", "Tax")
    if tax < 0:
        raise ApiError("Tax can't be negative")
    grand = subtotal + tax
    if grand <= 0:
        raise ApiError("The invoice total must be above zero")
    now = datetime.now(UTC)
    inv = TradeInvoice(
        reference=_ref("TINV"), merchant_id=merchant.id, buyer_name=buyer_name.strip()[:200], buyer_email=buyer_email,
        buyer_phone=buyer_phone, buyer_country=(buyer_country or None), seller_country=merchant.country_code,
        currency=currency, subtotal=subtotal, tax_total=tax, total=grand, payment_mode=payment_mode, status="issued",
        incoterm=(incoterm or None), notes=notes, due_at=now + timedelta(days=due_days) if due_days else None,
        expires_at=now + timedelta(days=expires_days), created_by_user_id=created_by,
        buyer_user_id=buyer.id if buyer else None,
    )
    if buyer is not None and not inv.buyer_email:
        inv.buyer_email = buyer.email
    db.add(inv)
    await db.flush()
    for line in lines:
        line.invoice_id = inv.id
        db.add(line)
    await db.flush()
    if buyer is not None:  # straight into the buyer's app: "Invoices to pay" + a push
        due = f", due {inv.due_at:%d %b}" if inv.due_at else ""
        await _notify(db, buyer.id, f"Invoice from {merchant.business_name}",
                      f"{_money(currency, grand)}{due}. Tap to review and pay (instantly or with escrow protection).",
                      related_type="trade_invoice", related_id=inv.reference)
    return inv


async def get_invoice(db: AsyncSession, reference: str, *, lock: bool = False) -> TradeInvoice:
    stmt = select(TradeInvoice).where(TradeInvoice.reference == (reference or "").upper())
    if lock:
        stmt = stmt.with_for_update()
    inv = (await db.execute(stmt)).scalar_one_or_none()
    if inv is None:
        raise ApiError("Invoice not found", status_code=404)
    return inv


async def invoice_items(db: AsyncSession, invoice: TradeInvoice) -> list[TradeInvoiceItem]:
    return list((await db.execute(select(TradeInvoiceItem).where(TradeInvoiceItem.invoice_id == invoice.id)
                                  .order_by(TradeInvoiceItem.line_no))).scalars())


async def cancel_invoice(db: AsyncSession, invoice: TradeInvoice) -> TradeInvoice:
    if invoice.status not in ("issued", "draft"):
        raise ApiError("Only unpaid invoices can be cancelled", status_code=409)
    invoice.status = "cancelled"
    await db.flush()
    return invoice


def _payable(invoice: TradeInvoice, mode: str) -> None:
    if invoice.status != "issued":
        raise ApiError("This invoice can't be paid (it's " + invoice.status.replace("_", " ") + ")", status_code=409)
    if invoice.expires_at and invoice.expires_at <= datetime.now(UTC):
        raise ApiError("This invoice has expired. Ask the supplier for a new one.", status_code=410)
    if invoice.payment_mode != "either" and invoice.payment_mode != mode:
        raise ApiError(f"This supplier only accepts {invoice.payment_mode} payment for this invoice")


async def _buyer_source(db: AsyncSession, buyer_id: uuid.UUID, card_id: str) -> WalletCard:
    try:
        cid = uuid.UUID(card_id)
    except ValueError as e:
        raise ApiError("Wallet not found", status_code=404) from e
    card = (await db.execute(select(WalletCard).where(WalletCard.id == cid, WalletCard.user_id == buyer_id)
                             .with_for_update())).scalar_one_or_none()
    if card is None:
        raise ApiError("Wallet not found", status_code=404)
    if card.frozen or card.blocked or card.flagged:
        raise ApiError("This wallet is restricted", status_code=403)
    return card


async def _debit_legs(db: AsyncSession, source: WalletCard, currency: str, total: Decimal):
    """Legs that take `total` of `currency` from the buyer (converting from
    another currency if needed). Returns (legs, buyer_amount, rate)."""
    if source.currency == currency:
        from app.ledger import funds

        await funds.require(db, source, total, what="pay this invoice")
        return [posting.debit(await ledger_accounts.wallet_account(db, source), total)], total, None
    from app.services import swap_service

    q = await swap_service.quote_for_target(db, source.currency, currency, total)
    from app.ledger import funds

    await funds.require(db, source, q.amount, what="pay this invoice")
    return await swap_service.fx_legs(db, q, source=source), q.amount, q.rate


async def _parties(db: AsyncSession, buyer_id: uuid.UUID, invoice: TradeInvoice) -> tuple[User, Merchant]:
    buyer = await db.get(User, buyer_id)
    if buyer is None or buyer.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    merchant = await db.get(Merchant, invoice.merchant_id)
    from app.services.merchant_service import require_can_transact

    require_can_transact(merchant)
    if merchant.user_id == buyer_id:
        raise ApiError("You can't pay your own business's invoice")
    if invoice.buyer_user_id is not None and invoice.buyer_user_id != buyer_id:
        raise ApiError("This invoice was sent to another BukkaPay customer", status_code=403)
    return buyer, merchant


async def pay_instant(db: AsyncSession, buyer_id: uuid.UUID, reference: str, *, from_card_id: str):
    invoice = await get_invoice(db, reference, lock=True)
    _payable(invoice, "instant")
    buyer, merchant = await _parties(db, buyer_id, invoice)
    source = await _buyer_source(db, buyer_id, from_card_id)
    fee = await fees.compute(db, "merchant_payment", invoice.total, currency=invoice.currency,
                             country=merchant.country_code, merchant_category=str(merchant.business_type))
    legs, paid, rate = await _debit_legs(db, source, invoice.currency, invoice.total)
    legs += [posting.credit(await ledger_accounts.merchant_account(db, merchant, invoice.currency), invoice.total - fee.fee),
             posting.credit(await chart.sys_account(db, "SYS_REVENUE_MERCHANT_FEES", invoice.currency), fee.fee)]
    entry = await posting.post(
        db, kind="trade_instant_payment", description=f"Trade invoice {invoice.reference} paid",
        legs=legs, details={"invoice": invoice.reference, "merchant_id": str(merchant.id), "buyer_id": str(buyer_id),
                            "fee": str(fee.fee), "fee_breakdown": fee.breakdown, "paid_from": source.currency,
                            "paid_amount": str(paid), "rate": str(rate) if rate else None})
    invoice.status, invoice.buyer_user_id = "paid", buyer_id
    await db.flush()
    receipt = await receipts.issue(db, invoice=invoice, entry=entry, buyer=buyer, merchant=merchant,
                                   kind="instant_payment", amount=invoice.total, currency=invoice.currency,
                                   fee=fee.fee, buyer_amount=paid if rate else None,
                                   buyer_currency=source.currency if rate else None, fx_rate=rate)
    await _notify(db, merchant.user_id, f"Invoice {invoice.reference} paid",
                  f"{buyer.name or 'Your buyer'} paid {_money(invoice.currency, invoice.total)}. "
                  f"{_money(invoice.currency, invoice.total - fee.fee)} is in your balance.",
                  related_type="merchant", related_id=str(merchant.id), kind="success")
    await _notify(db, buyer_id, "Supplier paid", f"{_money(invoice.currency, invoice.total)} to {merchant.business_name}. "
                  f"Receipt {receipt.receipt_number}.", related_type="trade_invoice", related_id=invoice.reference,
                  kind="success")
    return invoice, receipt


async def _escrow_fee(db: AsyncSession, merchant: Merchant, currency: str, amount: Decimal) -> tuple[Decimal, Decimal]:
    rule = await fees.compute(db, "trade_escrow", amount, currency=currency, country=merchant.country_code)
    rate = (rule.fee / amount).quantize(FOUR, rounding=ROUND_HALF_UP) if rule.rule_id else ESCROW_DEFAULT_RATE
    rate = min(max(rate, ESCROW_MIN_RATE), ESCROW_MAX_RATE)  # always 1.0–1.5%
    return rate, (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)


async def fund_escrow(db: AsyncSession, buyer_id: uuid.UUID, reference: str, *, from_card_id: str,
                      idempotency_key: str, release_condition: str = "buyer_confirmation") -> EscrowContract:
    if not idempotency_key:
        raise ApiError("An Idempotency-Key header is required", status_code=400)
    existing = (await db.execute(select(EscrowContract).where(
        EscrowContract.buyer_user_id == buyer_id, EscrowContract.idempotency_key == idempotency_key))).scalar_one_or_none()
    if existing is not None:
        return existing  # a retried request returns the same contract, never a second charge
    if release_condition not in ("buyer_confirmation", "delivery_verified"):
        raise ApiError("release_condition must be buyer_confirmation or delivery_verified")
    invoice = await get_invoice(db, reference, lock=True)
    _payable(invoice, "escrow")
    buyer, merchant = await _parties(db, buyer_id, invoice)
    source = await _buyer_source(db, buyer_id, from_card_id)
    rate_fee, fee = await _escrow_fee(db, merchant, invoice.currency, invoice.total)
    legs, paid, fx = await _debit_legs(db, source, invoice.currency, invoice.total)
    legs.append(posting.credit(await chart.sys_account(db, "SYS_TRADE_ESCROW", invoice.currency), invoice.total))
    entry = await posting.post(
        db, kind="trade_escrow_funded", description=f"Escrow for trade invoice {invoice.reference}",
        legs=legs, details={"invoice": invoice.reference, "merchant_id": str(merchant.id), "buyer_id": str(buyer_id),
                            "paid_from": source.currency, "paid_amount": str(paid), "rate": str(fx) if fx else None})
    contract = EscrowContract(
        reference=_ref("ESC"), invoice_id=invoice.id, buyer_user_id=buyer_id, merchant_id=merchant.id,
        currency=invoice.currency, amount=invoice.total, fee_rate=rate_fee, fee_amount=fee,
        buyer_currency=source.currency if fx else None, buyer_amount=paid if fx else None, fx_rate=fx,
        status="funded", release_condition=release_condition,
        auto_release_at=datetime.now(UTC) + timedelta(days=AUTO_RELEASE_DAYS), funded_entry_id=entry.id,
        idempotency_key=idempotency_key,
    )
    db.add(contract)
    invoice.status, invoice.buyer_user_id = "in_escrow", buyer_id
    await db.flush()
    db.add(EscrowEvent(contract_id=contract.id, event="funded", actor_type="buyer", actor_id=str(buyer_id),
                       details={"ledger": entry.reference}))
    await receipts.issue(db, invoice=invoice, contract=contract, entry=entry, buyer=buyer, merchant=merchant,
                         kind="escrow_funded", amount=invoice.total, currency=invoice.currency,
                         buyer_amount=paid if fx else None, buyer_currency=source.currency if fx else None, fx_rate=fx)
    await db.flush()
    await _notify(db, merchant.user_id, f"Escrow funded for {invoice.reference}",
                  f"{buyer.name or 'Your buyer'} put {_money(invoice.currency, invoice.total)} in escrow. Ship the goods: "
                  "the money is released to you when they confirm delivery.",
                  related_type="merchant", related_id=str(merchant.id), kind="success")
    await _notify(db, buyer_id, "Money held safely in escrow",
                  f"{_money(invoice.currency, invoice.total)} for {merchant.business_name} is held by BukkaPay. "
                  "Confirm delivery when your goods arrive to release it.", related_type="escrow",
                  related_id=contract.reference)
    return contract


async def get_contract(db: AsyncSession, reference: str, *, lock: bool = False) -> EscrowContract:
    stmt = select(EscrowContract).where(EscrowContract.reference == (reference or "").upper())
    if lock:
        stmt = stmt.with_for_update()
    c = (await db.execute(stmt)).scalar_one_or_none()
    if c is None:
        raise ApiError("Escrow not found", status_code=404)
    return c


# ─── settling: seller payouts and buyer refunds, whole or in parts ──────────
# released_amount + refunded_amount never exceed amount; the fee is charged only on what the seller actually receives
# (pro rata), and the last full release takes exactly what's left of fee_amount so rounding never drifts.

RESPONSE_HOURS = 72          # after the seller proves delivery, the buyer has this long to confirm or dispute
ABUSE_LOOKBACK_DAYS = 180
ABUSE_LOST_DISPUTES = 3      # buyers who lost this many disputes must attach documents to open another


def remaining(c: EscrowContract) -> Decimal:
    return c.amount - (c.released_amount or Decimal(0)) - (c.refunded_amount or Decimal(0))


def _fee_for(c: EscrowContract, part: Decimal) -> Decimal:
    charged = c.fee_charged or Decimal(0)
    if part == remaining(c) and not (c.refunded_amount or 0):
        return c.fee_amount - charged  # the whole contract goes to the seller: exactly the quoted fee
    return min((part * c.fee_rate).quantize(CENT, rounding=ROUND_HALF_UP), c.fee_amount - charged)


def _settle_status(c: EscrowContract) -> None:
    if remaining(c) > 0:
        return
    if c.released_amount == c.amount:
        c.status = "released"
    elif c.refunded_amount == c.amount:
        c.status = "refunded"
    else:
        c.status = "resolved"  # split between seller and buyer


def _open_check(c: EscrowContract, actor_type: str) -> None:
    if c.status not in ("funded", "disputed"):
        raise ApiError(f"This escrow is already {c.status}", status_code=409)
    if c.status == "disputed" and actor_type != "admin":
        raise ApiError("This escrow is under dispute — BukkaPay's trade desk will resolve it", status_code=409)


def _part(c: EscrowContract, amount) -> Decimal:
    part = remaining(c) if amount is None else _d(amount, "amount")
    if part <= 0 or part > remaining(c):
        raise ApiError(f"Amount must be between 0.01 and {remaining(c):.2f}")
    return part


async def _pay_seller(db: AsyncSession, c: EscrowContract, part: Decimal, *, actor_type: str, actor_id: str | None,
                      event: str, note: str | None):
    merchant = await db.get(Merchant, c.merchant_id)
    buyer = await db.get(User, c.buyer_user_id)
    fee = _fee_for(c, part)
    legs = [posting.debit(await chart.sys_account(db, "SYS_TRADE_ESCROW", c.currency), part),
            posting.credit(await ledger_accounts.merchant_account(db, merchant, c.currency), part - fee)]
    if fee > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_ESCROW_FEES", c.currency), fee))
    entry = await posting.post(
        db, kind="trade_escrow_released", description=f"Escrow {c.reference} released ({part:.2f} {c.currency})",
        legs=legs, details={"escrow": c.reference, "merchant_id": str(merchant.id), "fee": str(fee), "part": str(part)})
    c.released_amount = (c.released_amount or Decimal(0)) + part
    c.fee_charged = (c.fee_charged or Decimal(0)) + fee
    c.settled_entry_id = entry.id
    _settle_status(c)
    invoice = await db.get(TradeInvoice, c.invoice_id) if c.invoice_id else None
    if invoice is not None and c.status in ("released", "resolved", "refunded"):
        invoice.status = "released" if c.status != "refunded" else "refunded"
    await db.flush()
    db.add(EscrowEvent(contract_id=c.id, event=event, actor_type=actor_type, actor_id=actor_id, note=note,
                       details={"ledger": entry.reference, "amount": str(part), "fee": str(fee)}))
    receipt = await receipts.issue(db, invoice=invoice, contract=c, entry=entry, buyer=buyer, merchant=merchant,
                                   kind="escrow_released", amount=part, currency=c.currency, fee=fee)
    await db.flush()
    whole = c.status == "released"
    await _notify(db, merchant.user_id, f"Escrow {c.reference} {'released' if whole else 'part paid'}",
                  f"{_money(c.currency, part - fee)} is now in your balance."
                  + ("" if remaining(c) <= 0 else f" {_money(c.currency, remaining(c))} is still held."),
                  related_type="merchant", related_id=str(merchant.id), kind="success")
    await _notify(db, buyer.id if buyer else None, "Escrow paid to your supplier" if whole else "Part paid to your supplier",
                  f"{_money(c.currency, part)} paid to {merchant.business_name}. Receipt {receipt.receipt_number}.",
                  related_type="escrow", related_id=c.reference)
    return receipt


async def _refund_buyer(db: AsyncSession, c: EscrowContract, part: Decimal, *, actor_type: str, actor_id: str | None,
                        event: str, note: str | None):
    from app.services.wallet_service import get_or_create_currency_card

    merchant = await db.get(Merchant, c.merchant_id)
    buyer = await db.get(User, c.buyer_user_id)
    card = await get_or_create_currency_card(db, buyer.id, c.currency)
    entry = await posting.post(
        db, kind="trade_escrow_refunded", description=f"Escrow {c.reference} refunded ({part:.2f} {c.currency})",
        legs=[posting.debit(await chart.sys_account(db, "SYS_TRADE_ESCROW", c.currency), part),
              posting.credit(await ledger_accounts.wallet_account(db, card), part)],
        details={"escrow": c.reference, "buyer_id": str(buyer.id), "part": str(part)})
    c.refunded_amount = (c.refunded_amount or Decimal(0)) + part
    c.settled_entry_id = entry.id
    _settle_status(c)
    invoice = await db.get(TradeInvoice, c.invoice_id) if c.invoice_id else None
    if invoice is not None and c.status in ("released", "resolved", "refunded"):
        invoice.status = "refunded" if c.status == "refunded" else "released"
    await db.flush()
    db.add(EscrowEvent(contract_id=c.id, event=event, actor_type=actor_type, actor_id=actor_id, note=note,
                       details={"ledger": entry.reference, "amount": str(part)}))
    receipt = await receipts.issue(db, invoice=invoice, contract=c, entry=entry, buyer=buyer, merchant=merchant,
                                   kind="escrow_refunded", amount=part, currency=c.currency)
    await db.flush()
    await _notify(db, buyer.id, "Escrow refunded", f"{_money(c.currency, part)} is back in your {c.currency} wallet.",
                  related_type="escrow", related_id=c.reference, kind="success")
    await _notify(db, merchant.user_id, f"Escrow {c.reference}: {_money(c.currency, part)} refunded to the buyer",
                  "BukkaPay's trade desk decided this from both sides' evidence." if actor_type == "admin"
                  else "The money went back to the buyer.", related_type="merchant", related_id=str(merchant.id),
                  kind="warning")
    return receipt


async def release(db: AsyncSession, contract: EscrowContract, *, actor_type: str, actor_id: str | None,
                  event: str, note: str | None = None):
    """Pay the seller everything still held."""
    _open_check(contract, actor_type)
    if event.startswith("resolved"):
        contract.resolved_by, contract.resolution_note = actor_id, note
    receipt = await _pay_seller(db, contract, remaining(contract), actor_type=actor_type, actor_id=actor_id,
                                event=event, note=note)
    return contract, receipt


async def refund(db: AsyncSession, contract: EscrowContract, *, actor_type: str, actor_id: str | None,
                 event: str, note: str | None = None):
    """Give the buyer back everything still held."""
    _open_check(contract, actor_type)
    contract.resolved_by, contract.resolution_note = actor_id, note
    receipt = await _refund_buyer(db, contract, remaining(contract), actor_type=actor_type, actor_id=actor_id,
                                  event=event, note=note)
    return contract, receipt


async def release_part(db: AsyncSession, contract: EscrowContract, *, buyer_id: uuid.UUID, amount, note: str | None):
    """The buyer pays a deposit or milestone early (e.g. 30% on shipping); the rest stays protected."""
    _open_check(contract, "buyer")
    part = _part(contract, amount)
    if part == remaining(contract):
        raise ApiError("That's everything still held — use Confirm delivery to pay it all")
    receipt = await _pay_seller(db, contract, part, actor_type="buyer", actor_id=str(buyer_id), event="part_released",
                                note=(note or "").strip()[:500] or None)
    return contract, receipt


async def resolve_split(db: AsyncSession, contract: EscrowContract, *, seller_amount, admin: str, note: str):
    """Trade desk: part of what's held to the seller, the rest back to the buyer (e.g. goods arrived damaged)."""
    if contract.status != "disputed":
        raise ApiError("Only disputed escrows are resolved here", status_code=409)
    seller = _d(seller_amount, "sellerAmount")
    if seller <= 0 or seller >= remaining(contract):
        raise ApiError(f"The seller's share must be more than 0 and less than {remaining(contract):.2f} — "
                       "use Release or Refund for all of it")
    buyer_part = remaining(contract) - seller
    contract.resolved_by, contract.resolution_note = admin, note
    seller_receipt = await _pay_seller(db, contract, seller, actor_type="admin", actor_id=admin, event="resolved_split",
                                       note=note)
    buyer_receipt = await _refund_buyer(db, contract, buyer_part, actor_type="admin", actor_id=admin,
                                        event="resolved_split", note=note)
    return contract, [seller_receipt, buyer_receipt]


# ─── delivery proof, evidence and dispute records ───────────────────────────


def _docs(document_ids) -> list[str]:
    ids = [str(d).strip()[:64] for d in (document_ids or []) if str(d).strip()]
    if len(ids) > 10:
        raise ApiError("Attach at most 10 documents")
    return ids


async def mark_delivery(db: AsyncSession, contract: EscrowContract, *, stage: str, actor_id: str, note: str | None,
                        tracking: str | None, document_ids=None) -> EscrowContract:
    """The seller records shipping or proves delivery. Proof of delivery starts the buyer's 72-hour window: confirm or
    dispute with evidence, otherwise the money is released automatically. Never makes the window longer."""
    if contract.status != "funded":
        raise ApiError("Only a funded escrow can be updated", status_code=409)
    if stage not in ("shipped", "delivered"):
        raise ApiError("stage must be shipped or delivered")
    docs = _docs(document_ids)
    now = datetime.now(UTC)
    proof = dict(contract.delivery_proof or {})
    proof[stage] = {"at": now.isoformat(), "note": (note or "").strip()[:1000] or None,
                    "tracking": (tracking or "").strip()[:120] or None, "documents": docs}
    contract.delivery_proof = proof
    if stage == "shipped":
        contract.shipped_at = now
    else:
        if not ((note or "").strip() or docs or (tracking or "").strip()):
            raise ApiError("Add proof of delivery: a note, a tracking number or a signed delivery document")
        contract.delivered_at = now
        deadline = now + timedelta(hours=RESPONSE_HOURS)
        if contract.auto_release_at is None or deadline < contract.auto_release_at:
            contract.auto_release_at = deadline
    await db.flush()
    db.add(EscrowEvent(contract_id=contract.id, event=stage, actor_type="merchant", actor_id=actor_id, note=note,
                       details={"tracking": tracking, "documents": docs}))
    await db.flush()
    merchant = await db.get(Merchant, contract.merchant_id)
    assert merchant is not None
    if stage == "shipped":
        await _notify(db, contract.buyer_user_id, f"{merchant.business_name} shipped your order",
                      f"Escrow {contract.reference}" + (f" · tracking {tracking}" if tracking else "") + ". "
                      "Your money stays held until you confirm delivery.", related_type="escrow",
                      related_id=contract.reference)
    else:
        await _notify(db, contract.buyer_user_id, f"Delivered: please confirm within {RESPONSE_HOURS} hours",
                      f"{merchant.business_name} says your goods for escrow {contract.reference} were delivered. "
                      "Confirm to pay them, or open a dispute with photos or documents. If you do nothing, "
                      f"{_money(contract.currency, remaining(contract))} is released automatically on "
                      f"{contract.auto_release_at:%d %b %H:%M} UTC.", related_type="escrow",
                      related_id=contract.reference, kind="warning")
    return contract


async def add_evidence(db: AsyncSession, contract: EscrowContract, *, actor_type: str, actor_id: str, note: str,
                       document_ids=None) -> EscrowContract:
    if contract.status not in ("funded", "disputed"):
        raise ApiError(f"This escrow is already {contract.status}", status_code=409)
    if len((note or "").strip()) < 5:
        raise ApiError("Describe what this evidence shows")
    db.add(EscrowEvent(contract_id=contract.id, event="evidence", actor_type=actor_type, actor_id=actor_id,
                       note=note.strip()[:2000], details={"documents": _docs(document_ids)}))
    await db.flush()
    return contract


async def dispute_record(db: AsyncSession, buyer_id) -> dict:
    """How this buyer's past disputes went: trade-desk context and abuse protection for sellers."""
    since = datetime.now(UTC) - timedelta(days=ABUSE_LOOKBACK_DAYS)
    rows = (await db.execute(select(EscrowContract.status, EscrowContract.released_amount, EscrowContract.amount)
                             .where(EscrowContract.buyer_user_id == buyer_id, EscrowContract.disputed_at.is_not(None),
                                    EscrowContract.disputed_at >= since))).all()
    lost = sum(1 for s, rel, amt in rows if s == "released")
    won = sum(1 for s, rel, amt in rows if s == "refunded")
    split = sum(1 for s, rel, amt in rows if s == "resolved")
    return {"disputes": len(rows), "lost": lost, "won": won, "split": split,
            "open": sum(1 for s, *_ in rows if s == "disputed"), "flagged": lost >= ABUSE_LOST_DISPUTES,
            "lookbackDays": ABUSE_LOOKBACK_DAYS}


async def open_dispute(db: AsyncSession, contract: EscrowContract, *, actor_type: str, actor_id: str, reason: str,
                       claimed_refund=None, document_ids=None):
    if contract.status != "funded":
        raise ApiError("Only a funded escrow can be disputed", status_code=409)
    reason = (reason or "").strip()
    docs = _docs(document_ids)
    if len(reason) < 10:
        raise ApiError("Describe the problem (at least 10 characters)")
    claim = None
    if actor_type == "buyer":
        if contract.delivered_at is not None and len(reason) < 30 and not docs:
            raise ApiError("The seller proved delivery. Explain exactly what's wrong (at least 30 characters) or attach "
                           "photos or documents.")
        if (await dispute_record(db, contract.buyer_user_id))["flagged"] and not docs:
            raise ApiError("Attach photos or documents to open a dispute: several recent disputes on your account were "
                           "decided in the seller's favour.")
        if claimed_refund not in (None, ""):
            claim = _d(claimed_refund, "claimedRefund")
            if claim <= 0 or claim > remaining(contract):
                raise ApiError(f"The refund you ask for must be between 0.01 and {remaining(contract):.2f}")
    contract.status, contract.dispute_reason, contract.disputed_at = "disputed", reason[:2000], datetime.now(UTC)
    contract.claimed_refund = claim
    invoice = await db.get(TradeInvoice, contract.invoice_id) if contract.invoice_id else None
    if invoice is not None:
        invoice.status = "disputed"
    await db.flush()
    db.add(EscrowEvent(contract_id=contract.id, event="disputed", actor_type=actor_type, actor_id=actor_id,
                       note=reason[:2000], details={"documents": docs, "claimedRefund": str(claim) if claim else None}))
    await db.flush()
    merchant = await db.get(Merchant, contract.merchant_id)
    msg = ("BukkaPay's trade desk decides from both sides' evidence — add yours on the escrow. The money stays held "
           "until then; it can be split if only part of the order is in question.")
    if actor_type == "buyer":
        await _notify(db, merchant.user_id, f"Dispute on escrow {contract.reference}",
                      f"The buyer opened a dispute{f' asking for {_money(contract.currency, claim)} back' if claim else ''}. "
                      f"{msg}", related_type="merchant", related_id=str(merchant.id), kind="warning")
    else:
        await _notify(db, contract.buyer_user_id, f"Dispute on escrow {contract.reference}",
                      f"{merchant.business_name} opened a dispute. {msg}", related_type="escrow",
                      related_id=contract.reference, kind="warning")
    return contract


async def release_due(db: AsyncSession, now: datetime | None = None) -> int:
    """Auto-release funded (undisputed) escrows past their release date."""
    now = now or datetime.now(UTC)
    due = list((await db.execute(select(EscrowContract).where(
        EscrowContract.status == "funded", EscrowContract.auto_release_at <= now).with_for_update(skip_locked=True)
        .limit(200))).scalars())
    for c in due:
        await release(db, c, actor_type="system", actor_id=None, event="auto_released")
    return len(due)
