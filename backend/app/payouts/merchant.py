"""Global payouts for merchants: a business pays out its balance to approved beneficiaries,
on the same payout engine customers use (app.payouts.service: FX quote, rail, idempotency,
status machine, settlement, reversal, reconciliation). Only the source differs: the money
comes from the merchant's ledger account, never a wallet.

Controls, all server-side:
- Feature `merchant.global_payouts`, business verification (KYB) approved, merchant can transact.
- Beneficiaries belong to one merchant and are screened (sanctions) before every payout.
- A payout requested by staff waits for the owner's approval (merchant maker-checker); the
  owner's own payouts go straight on. The quote is refreshed at approval if it expired.
- Duplicate guard: the same beneficiary and amount within 10 minutes needs explicit confirmation.
- Limits: transaction_limits product `merchant_payout` (country / currency / KYC level).
- Above BukkaPay's review threshold (per currency, Admin → Global payouts) the money is taken
  into in-transit and the payout waits for a BukkaPay admin (danger code + reason) before it
  reaches the rail; a rejection returns the full amount.
- Completed only on the rail's confirmation (webhook or status poll) — never on submission.
"""
from __future__ import annotations

import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.money import Minor
from app.core.redis import get_redis
from app.ledger import accounts as ledger_accounts
from app.ledger import posting
from app.models.merchant import Merchant
from app.models.payouts import Payout, PayoutRecipient
from app.models.user import User
from app.network import fees, limits, outbox
from app.payouts import rails as rails_mod
from app.payouts import service as engine
from app.payouts.states import PAYOUT

REVIEW_KEY = "payouts:merchant_review_threshold"
DEFAULT_REVIEW = {"USD": "5000", "ZAR": "90000", "BWP": "70000"}  # admin-editable
DUPLICATE_WINDOW = timedelta(minutes=10)
APPROVERS = {"owner"}

STATUS_LABEL = {
    "quoted": "Draft", "pending_approval": "Pending approval", "confirmed": "Processing",
    "under_review": "Under review", "submitted": "Submitted to provider", "processing": "Processing",
    "paid": "Completed", "failed": "Failed", "returned": "Returned", "reversed": "Reversed",
    "rejected": "Rejected", "expired": "Expired", "cancelled": "Cancelled",
}


def _dec(amount: int, ccy: str) -> Decimal:
    return engine._dec(amount, ccy)


async def review_thresholds() -> dict[str, str]:
    raw = await get_redis().get(REVIEW_KEY)
    out = dict(DEFAULT_REVIEW)
    if raw:
        try:
            out.update(json.loads(raw))
        except ValueError:
            pass
    return out


async def set_review_thresholds(values: dict) -> dict[str, str]:
    clean = {}
    for ccy, amount in (values or {}).items():
        code = str(ccy).upper()
        if len(code) != 3 or not code.isalpha():
            raise ApiError(f"Invalid currency {ccy}")
        clean[code] = str(posting.parse_amount(str(amount), field=f"{code} threshold"))
    merged = {**(await review_thresholds()), **clean}
    await get_redis().set(REVIEW_KEY, json.dumps(merged))
    return merged


async def _gate(db: AsyncSession, merchant: Merchant) -> User:
    from app.features import service as features
    from app.services.merchant_service import require_can_transact

    owner = await db.get(User, merchant.user_id)
    await features.require(db, owner, "merchant.global_payouts")
    if merchant.kyb_status != "approved":
        raise ApiError("Business verification must be approved before paying out", status_code=403)
    require_can_transact(merchant)
    return owner


# ─── beneficiaries ──────────────────────────────────────────────────────────


async def add_beneficiary(db: AsyncSession, merchant: Merchant, user_id, data: dict) -> PayoutRecipient:
    from app.payouts.validation import validate_recipient

    await _gate(db, merchant)
    clean = validate_recipient(
        country=data.get("country") or "", method=data.get("method") or "", currency=data.get("currency") or "",
        first_name=data.get("first_name") or "", last_name=data.get("last_name") or "",
        account_number=data.get("account_number"), branch_code=data.get("branch_code"), bank_code=data.get("bank_code"),
        msisdn=data.get("msisdn"), operator=data.get("operator"))
    r = PayoutRecipient(user_id=user_id, merchant_id=merchant.id, nickname=(data.get("nickname") or "")[:60] or None,
                        bank_name=data.get("bank_name"), extra={}, **clean)
    db.add(r)
    await db.flush()
    return r


async def beneficiary(db: AsyncSession, merchant: Merchant, recipient_id) -> PayoutRecipient:
    try:
        rid = uuid.UUID(str(recipient_id))
    except ValueError:
        raise ApiError("Beneficiary not found", status_code=404) from None
    r = (await db.execute(select(PayoutRecipient).where(
        PayoutRecipient.id == rid, PayoutRecipient.merchant_id == merchant.id,
        PayoutRecipient.deleted_at.is_(None)))).scalar_one_or_none()
    if r is None:
        raise ApiError("Beneficiary not found", status_code=404)
    return r


# ─── quote → submit → (approve) → (review) → rail ──────────────────────────


async def _price(db: AsyncSession, merchant: Merchant, recipient: PayoutRecipient, source_ccy: str, amount: int,
                 side: str) -> dict:
    from app.services import swap_service

    rate, spread = None, 0
    try:
        if side == "send":
            send = amount
            if source_ccy == recipient.currency:
                receive = send
            else:
                q = await swap_service.quote(db, source_ccy, recipient.currency, _dec(send, source_ccy))
                receive = engine._minor(q.receive, recipient.currency)
                spread, rate = engine._minor(q.spread, recipient.currency), q.rate
        elif side == "receive":
            receive = amount
            if source_ccy == recipient.currency:
                send = receive
            else:
                q = await swap_service.quote_for_target(db, source_ccy, recipient.currency,
                                                        _dec(receive, recipient.currency))
                send = engine._minor(q.amount, source_ccy)
                spread, rate = engine._minor(q.spread, recipient.currency), q.rate
        else:
            raise ApiError("side must be send or receive")
    except ApiError as e:
        if e.status_code == 409:
            raise ApiError(f"Paying out {source_ccy} to a {recipient.currency} account isn't available yet",
                           status_code=409) from e
        raise
    if receive <= 0 or send <= 0:
        raise ApiError("Amount is too small")
    fee = engine._minor((await fees.compute(db, "payout", _dec(send, source_ccy), currency=source_ccy,
                                            country=merchant.country_code, method=recipient.method,
                                            customer_type="business")).fee, source_ccy)
    rail_code = rails_mod.code_for_country(recipient.country)
    try:  # the rail must serve this corridor before anything is promised
        await rails_mod.by_code(rail_code).quote(send=Minor(send, source_ccy), receive_currency=recipient.currency,
                                                 country=recipient.country, method=recipient.method)
    except rails_mod.RailUnavailable as e:
        raise ApiError(f"Payouts to this country are temporarily unavailable: {e}", status_code=503) from e
    return {"send": send, "receive": receive, "fee": fee, "rate": rate, "spread": spread, "rail": rail_code}


async def quote(db: AsyncSession, merchant: Merchant, user_id, *, recipient_id, source_currency: str, amount: int,
                side: str = "send", purpose: str | None = None) -> Payout:
    await _gate(db, merchant)
    recipient = await beneficiary(db, merchant, recipient_id)
    source_currency = (source_currency or "").upper()
    if amount <= 0:
        raise ApiError("Enter an amount")
    price = await _price(db, merchant, recipient, source_currency, amount, side)
    payout = Payout(
        reference="MPO-" + secrets.token_hex(5).upper(), idempotency_key="mpo_" + uuid.uuid4().hex,
        user_id=user_id, merchant_id=merchant.id, source_wallet_id=None, recipient_id=recipient.id,
        rail=price["rail"], status="quoted", country=recipient.country, method=recipient.method,
        send_currency=source_currency, send_amount=price["send"], fee_amount=price["fee"],
        receive_currency=recipient.currency, receive_amount=price["receive"], fx_rate=price["rate"],
        fx_spread_amount=price["spread"], purpose=(purpose or "")[:40] or None,
        quote_expires_at=datetime.now(UTC) + timedelta(seconds=get_settings().payout_quote_ttl_seconds))
    db.add(payout)
    await db.flush()
    return payout


async def own(db: AsyncSession, merchant: Merchant, payout_id) -> Payout:
    try:
        pid = uuid.UUID(str(payout_id))
    except ValueError:
        raise ApiError("Payout not found", status_code=404) from None
    p = (await db.execute(select(Payout).where(Payout.id == pid, Payout.merchant_id == merchant.id)
                          .with_for_update())).scalar_one_or_none()
    if p is None:
        raise ApiError("Payout not found", status_code=404)
    return p


async def _duplicate(db: AsyncSession, payout: Payout) -> bool:
    since = datetime.now(UTC) - DUPLICATE_WINDOW
    return (await db.execute(select(func.count(Payout.id)).where(
        Payout.merchant_id == payout.merchant_id, Payout.recipient_id == payout.recipient_id,
        Payout.send_amount == payout.send_amount, Payout.id != payout.id, Payout.created_at >= since,
        Payout.status.notin_(("quoted", "expired", "cancelled", "rejected", "reversed"))))).scalar_one() > 0


async def submit(db: AsyncSession, merchant: Merchant, user_id, role: str, payout_id, *,
                 confirm_duplicate: bool = False) -> Payout:
    """The requester (PIN checked by the route) sends the payout on. Staff → pending the owner."""
    owner = await _gate(db, merchant)
    payout = await own(db, merchant, payout_id)
    if payout.status != "quoted":
        return payout  # a replayed tap
    if payout.quote_expires_at <= datetime.now(UTC):
        raise ApiError("This quote has expired. Get a new quote.", status_code=409)
    if not confirm_duplicate and await _duplicate(db, payout):
        raise ApiError("You paid this beneficiary the same amount in the last 10 minutes. Confirm it's not a "
                       "duplicate to continue.", status_code=409)
    await limits.check(db, owner, "merchant_payout", _dec(payout.send_amount + payout.fee_amount, payout.send_currency),
                       currency=payout.send_currency, country=merchant.country_code)
    if role not in APPROVERS:
        await PAYOUT.move(db, payout, "pending_approval", actor=str(user_id))
        await _notify_owner(db, merchant, payout)
        await db.flush()
        return payout
    return await _confirm(db, merchant, owner, payout, actor=user_id)


async def approve(db: AsyncSession, merchant: Merchant, approver_id, payout_id) -> Payout:
    owner = await _gate(db, merchant)
    payout = await own(db, merchant, payout_id)
    if payout.status != "pending_approval":
        raise ApiError(f"This payout is {STATUS_LABEL.get(payout.status, payout.status).lower()}")
    if payout.user_id == approver_id:
        raise ApiError("Someone other than the requester must approve", status_code=403)
    if payout.quote_expires_at <= datetime.now(UTC):  # refresh the rate before money moves
        recipient = await db.get(PayoutRecipient, payout.recipient_id)
        price = await _price(db, merchant, recipient, payout.send_currency, payout.send_amount, "send")
        payout.receive_amount, payout.fee_amount = price["receive"], price["fee"]
        payout.fx_rate, payout.fx_spread_amount, payout.rail = price["rate"], price["spread"], price["rail"]
        payout.quote_expires_at = datetime.now(UTC) + timedelta(seconds=get_settings().payout_quote_ttl_seconds)
    payout.approved_by, payout.approved_at = approver_id, datetime.now(UTC)
    return await _confirm(db, merchant, owner, payout, actor=approver_id)


async def reject(db: AsyncSession, merchant: Merchant, approver_id, payout_id, reason: str) -> Payout:
    payout = await own(db, merchant, payout_id)
    if payout.status != "pending_approval":
        raise ApiError("Only payouts waiting for approval can be rejected")
    payout.failure_reason = (reason or "Rejected by the business owner")[:500]
    await PAYOUT.move(db, payout, "rejected", actor=str(approver_id), reason="merchant_rejected")
    await db.flush()
    return payout


async def _confirm(db: AsyncSession, merchant: Merchant, owner: User, payout: Payout, *, actor) -> Payout:
    recipient = await db.get(PayoutRecipient, payout.recipient_id)
    from app.payouts.validation import required_extra

    for f in required_extra(payout.country, payout.method):
        if f == "purpose" and not payout.purpose:
            raise ApiError("Choose the reason for this payment")
    await engine._screen_recipient(db, owner, recipient)
    total = _dec(payout.send_amount + payout.fee_amount, payout.send_currency)
    source = await ledger_accounts.merchant_account(db, merchant, payout.send_currency)
    entry = await posting.post(
        db, kind="payout_debit", description=f"Merchant payout {payout.reference} to {recipient.first_name} {recipient.last_name}",
        legs=[posting.debit(source, total), posting.credit(await engine._in_transit(db, payout.send_currency), total)],
        details={"payout_id": str(payout.id), "reference": payout.reference, "merchant_id": str(merchant.id)},
        insufficient_message=f"Not enough {payout.send_currency} in the business balance (including the fee)")
    payout.debit_entry_id, payout.confirmed_at = entry.id, datetime.now(UTC)
    await PAYOUT.move(db, payout, "confirmed", actor=str(actor))
    from app.network import compliance

    await compliance.evaluate(db, user=owner, amount=total, currency=payout.send_currency, kind="cross_border",
                              reference=payout.reference, country=payout.country)
    threshold = Decimal((await review_thresholds()).get(payout.send_currency, "0") or "0")
    if threshold > 0 and total >= threshold:
        await PAYOUT.move(db, payout, "under_review", reason="above_review_threshold")
    else:
        await outbox.enqueue(db, "payout.execute", {"payout_id": str(payout.id)})
    from app.merchants import webhooks_out

    await webhooks_out.emit(db, merchant.id, "payout.submitted", {
        "payoutId": str(payout.id), "reference": payout.reference, "status": payout.status,
        "amount": str(_dec(payout.send_amount, payout.send_currency)), "currency": payout.send_currency})
    await db.flush()
    return payout


async def admin_review(db: AsyncSession, payout_id, *, decision: str, note: str | None, admin_id) -> Payout:
    try:
        pid = uuid.UUID(str(payout_id))
    except ValueError:
        raise ApiError("Payout not found", status_code=404) from None
    payout = (await db.execute(select(Payout).where(Payout.id == pid).with_for_update())).scalar_one_or_none()
    if payout is None or payout.merchant_id is None:
        raise ApiError("Payout not found", status_code=404)
    if payout.status != "under_review":
        raise ApiError("Only payouts under review can be decided here")
    payout.reviewed_by, payout.reviewed_at = admin_id, datetime.now(UTC)
    payout.review_note = (note or "").strip()[:500] or None
    if decision == "approve":
        await PAYOUT.move(db, payout, "confirmed", actor=str(admin_id) if admin_id else "system", reason="review_approved")
        await outbox.enqueue(db, "payout.execute", {"payout_id": str(payout.id)})
    elif decision == "reject":
        if not payout.review_note:
            raise ApiError("Say why the payout is rejected")
        payout.failure_reason = f"Rejected after review: {payout.review_note}"
        await engine._refund(db, payout, "rejected", final_state="rejected")
    else:
        raise ApiError("Decision must be approve or reject")
    await db.flush()
    return payout


async def _notify_owner(db: AsyncSession, merchant: Merchant, payout: Payout) -> None:
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, merchant.user_id, NotificationType.INFO, "Payout waiting for your approval",
        f"{payout.reference}: {payout.send_currency} {_dec(payout.send_amount, payout.send_currency):.2f} "
        f"from {merchant.business_name}.", related_id=str(payout.id), related_type="payout")


async def balances(db: AsyncSession, merchant: Merchant) -> list[dict]:
    from app.models.ledger import LedgerAccount

    rows = (await db.execute(select(LedgerAccount).where(LedgerAccount.code.like(f"merchant:{merchant.id}:%")))).scalars()
    return [{"currency": a.currency, "balance": f"{a.balance:.2f}"} for a in rows]


def present(p: Payout, recipient: PayoutRecipient | None = None) -> dict:
    return {
        "id": str(p.id), "reference": p.reference, "status": p.status, "statusLabel": STATUS_LABEL.get(p.status, p.status),
        "sendCurrency": p.send_currency, "sendAmount": f"{_dec(p.send_amount, p.send_currency):.2f}",
        "fee": f"{_dec(p.fee_amount, p.send_currency):.2f}",
        "total": f"{_dec(p.send_amount + p.fee_amount, p.send_currency):.2f}",
        "receiveCurrency": p.receive_currency, "receiveAmount": f"{_dec(p.receive_amount, p.receive_currency):.2f}",
        "rate": str(p.fx_rate) if p.fx_rate is not None else None, "rail": p.rail, "country": p.country,
        "method": p.method, "providerReference": p.provider_reference, "failureReason": p.failure_reason,
        "purpose": p.purpose, "quoteExpiresAt": p.quote_expires_at.isoformat(),
        "requestedBy": str(p.user_id), "approvedAt": p.approved_at.isoformat() if p.approved_at else None,
        "reviewNote": p.review_note, "createdAt": p.created_at.isoformat() if p.created_at else None,
        "completedAt": p.completed_at.isoformat() if p.completed_at else None,
        "beneficiary": ({"id": str(recipient.id), "name": f"{recipient.first_name} {recipient.last_name}",
                         "nickname": recipient.nickname, "country": recipient.country, "currency": recipient.currency,
                         "method": recipient.method} if recipient else None),
    }
