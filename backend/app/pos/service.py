"""POS Connect core: payment sessions, the dynamic QR, the customer payment and refunds.

Merchant-presented dynamic QR only. Lifecycle of a session:

    POS  POST /api/v1/pos/transactions      → qr_generated (QR returned; expires after the integration's TTL)
    app  scan (customer opens it)           → pending_customer
    app  pay (PIN / biometric, wallet)      → successful   (one journal entry; webhook pos.payment.succeeded)
                                              — or the request fails and the session stays payable
    POS  cancel                              → cancelled   (only before payment)
    job  expiry                              → expired
    POS  refunds                             → partially_refunded / refunded

QR payload: ``bukkapay:pos:v1:<reference>:<sig>`` — an opaque random reference and an HMAC of it. Nothing else: the
app always fetches the checkout (merchant, store, till, amount, currency) from this server, so a QR can't be edited
to change the amount or point at another merchant. A session is paid at most once: the row is locked for the
payment and only a payable status moves to successful.

Money: the customer's wallet is debited (converting through the FX pools when paying from another currency, at the
quoted rate shown before authorisation), the merchant's ledger account is credited net of the merchant fee, and
fees go to revenue — all in one balanced journal entry. Fees come only from admin fee rules (products "pos_payment"
for the merchant fee and "pos_customer_fee" for any customer-facing fee; none configured → zero).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.merchant import Merchant
from app.models.pos import PosIntegration, PosPaymentSession, PosRefund, PosStore, PosTerminal
from app.models.user import User
from app.models.wallet import WalletCard
from app.network import fees
from app.pos import adapters

PREFIX = "bukkapay:pos:v1:"
PAYABLE = ("qr_generated", "pending_customer")
PAID = ("successful", "partially_refunded", "refunded", "refund_pending")


# ─── QR ────────────────────────────────────────────────────────────────────


def qr_payload(reference: str) -> str:
    return f"{PREFIX}{reference}:{crypto.sign(f'pos:{reference}')[:32]}"


def parse_qr(payload: str) -> str:
    """The session reference from a scanned payload, or an error for anything that isn't a valid POS Connect QR."""
    raw = (payload or "").strip()
    if not raw.startswith(PREFIX):
        raise ApiError("This isn't a BukkaPay checkout code", status_code=400)
    try:
        reference, sig = raw[len(PREFIX):].rsplit(":", 1)
    except ValueError:
        raise ApiError("This checkout code is damaged. Ask the cashier to show it again.", status_code=400) from None
    if not hmac.compare_digest(crypto.sign(f"pos:{reference}")[:32], sig):
        raise ApiError("This checkout code isn't valid", status_code=400)
    return reference


# ─── integration, stores, tills ────────────────────────────────────────────


async def integration(db: AsyncSession, merchant: Merchant) -> PosIntegration | None:
    return (await db.execute(select(PosIntegration).where(PosIntegration.merchant_id == merchant.id))).scalar_one_or_none()


async def _usable_integration(db: AsyncSession, merchant: Merchant, mode: str) -> PosIntegration:
    integ = await integration(db, merchant)
    if integ is None:
        raise ApiError("POS Connect isn't set up for this merchant", status_code=403)
    if integ.status in ("suspended", "rejected"):
        raise ApiError(f"POS Connect is {integ.status} for this merchant", status_code=403)
    if mode == "live" and integ.status != "active":
        raise ApiError("POS Connect is awaiting BukkaPay approval: use a test key in the sandbox until then",
                       status_code=403)
    return integ


async def _store_and_till(db: AsyncSession, merchant: Merchant, store_code: str, terminal_code: str
                          ) -> tuple[PosStore, PosTerminal]:
    store = (await db.execute(select(PosStore).where(PosStore.merchant_id == merchant.id,
                                                     PosStore.code == store_code))).scalar_one_or_none()
    if store is None or store.status != "active":
        raise ApiError("Unknown or inactive storeId", status_code=422)
    till = (await db.execute(select(PosTerminal).where(PosTerminal.store_id == store.id,
                                                       PosTerminal.code == terminal_code))).scalar_one_or_none()
    if till is None or till.status != "active":
        raise ApiError("Unknown or inactive terminalId for this store", status_code=422)
    return store, till


# ─── merchant API ──────────────────────────────────────────────────────────


def _ref() -> str:
    return "pos_" + secrets.token_urlsafe(24).replace("-", "x").replace("_", "y")


async def _expire_if_due(db: AsyncSession, s: PosPaymentSession) -> None:
    if s.status in PAYABLE and s.expires_at <= datetime.now(UTC):
        s.status = "expired"
        await _emit(db, s, "pos.payment.expired")


async def create_session(db: AsyncSession, merchant: Merchant, *, mode: str, idempotency_key: str | None,
                         body: dict) -> tuple[PosPaymentSession, bool]:
    """(session, created). Same Idempotency-Key + same request → the same session; a different request → 409."""
    from app.services.merchant_service import require_can_transact

    key = (idempotency_key or "").strip()
    if not key or len(key) > 120:
        raise ApiError("An Idempotency-Key header (up to 120 characters) is required", status_code=400)
    integ = await _usable_integration(db, merchant, mode)
    req = adapters.get(integ.adapter).parse_checkout(body)
    request_hash = hashlib.sha256(json.dumps(
        [req.store_code, req.terminal_code, req.merchant_reference, str(req.amount), req.currency, req.description,
         req.basket_reference], separators=(",", ":")).encode()).hexdigest()
    existing = (await db.execute(select(PosPaymentSession).where(
        PosPaymentSession.merchant_id == merchant.id, PosPaymentSession.idempotency_key == key))).scalar_one_or_none()
    if existing is not None:
        if existing.request_hash != request_hash:
            raise ApiError("This Idempotency-Key was already used for a different payment request", status_code=409)
        await _expire_if_due(db, existing)
        return existing, False
    require_can_transact(merchant)
    store, till = await _store_and_till(db, merchant, req.store_code, req.terminal_code)
    allowed = [c.upper() for c in (integ.allowed_currencies or [])] or [merchant.settlement_currency]
    if req.currency not in allowed:
        raise ApiError(f"{req.currency} isn't enabled for this merchant (allowed: {', '.join(allowed)})", status_code=422)
    if integ.per_payment_limit is not None and req.amount > integ.per_payment_limit:
        raise ApiError(f"Above the per-payment limit of {req.currency} {integ.per_payment_limit}", status_code=422)
    if integ.daily_limit is not None:
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        paid = Decimal((await db.execute(select(func.coalesce(func.sum(PosPaymentSession.amount), 0)).where(
            PosPaymentSession.merchant_id == merchant.id, PosPaymentSession.mode == mode,
            PosPaymentSession.currency == req.currency, PosPaymentSession.status.in_(PAID),
            PosPaymentSession.paid_at >= today))).scalar_one())
        if paid + req.amount > integ.daily_limit:
            raise ApiError("Above this merchant's daily POS Connect limit", status_code=422)
    now = datetime.now(UTC)
    s = PosPaymentSession(reference=_ref(), merchant_id=merchant.id, store_id=store.id, terminal_id=till.id, mode=mode,
                          merchant_reference=req.merchant_reference, idempotency_key=key, request_hash=request_hash,
                          amount=req.amount, currency=req.currency, description=req.description,
                          basket_reference=req.basket_reference, pos_timestamp=req.pos_timestamp,
                          status="qr_generated", expires_at=now + timedelta(seconds=integ.qr_ttl_seconds),
                          customer_fee=Decimal("0"), merchant_fee=Decimal("0"), refunded_amount=Decimal("0"))
    db.add(s)
    till.last_seen_at = now
    await db.flush()
    return s, True


async def get_for_merchant(db: AsyncSession, merchant: Merchant, reference: str, *, lock: bool = False
                           ) -> PosPaymentSession:
    q = select(PosPaymentSession).where(PosPaymentSession.reference == reference,
                                        PosPaymentSession.merchant_id == merchant.id)
    s = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if s is None:
        raise ApiError("Transaction not found", status_code=404)
    await _expire_if_due(db, s)
    return s


async def qr_for(db: AsyncSession, merchant: Merchant, reference: str) -> PosPaymentSession:
    s = await get_for_merchant(db, merchant, reference)
    if s.status not in PAYABLE:
        raise ApiError(f"This transaction is {s.status}: create a new payment request", status_code=409)
    return s


async def cancel(db: AsyncSession, merchant: Merchant, reference: str) -> PosPaymentSession:
    s = await get_for_merchant(db, merchant, reference, lock=True)
    if s.status in ("cancelled", "expired"):
        return s
    if s.status not in PAYABLE:
        raise ApiError(f"This transaction is {s.status} and can't be cancelled" +
                       ("; refund it instead" if s.status in PAID else ""), status_code=409)
    s.status, s.cancelled_at = "cancelled", datetime.now(UTC)
    await _emit(db, s, "pos.payment.cancelled")
    await db.flush()
    return s


async def expire_due(db: AsyncSession, *, limit: int = 500) -> int:
    rows = (await db.execute(select(PosPaymentSession).where(
        PosPaymentSession.status.in_(PAYABLE), PosPaymentSession.expires_at <= datetime.now(UTC))
        .with_for_update(skip_locked=True).limit(limit))).scalars().all()
    for s in rows:
        await _expire_if_due(db, s)
    await db.commit()
    return len(rows)


# ─── webhooks ──────────────────────────────────────────────────────────────


async def _emit(db: AsyncSession, s: PosPaymentSession, event: str, extra: dict | None = None) -> None:
    from app.merchants import webhooks_out

    store = await db.get(PosStore, s.store_id)
    till = await db.get(PosTerminal, s.terminal_id)
    await webhooks_out.emit(db, s.merchant_id, event, {**session_dict(s, store, till), **(extra or {})})


def session_dict(s: PosPaymentSession, store: PosStore | None = None, till: PosTerminal | None = None) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"transactionId": s.reference, "merchantReference": s.merchant_reference, "status": s.status,
            "mode": s.mode, "amount": str(s.amount), "currency": s.currency, "description": s.description,
            "basketReference": s.basket_reference, "storeId": store.code if store else None,
            "terminalId": till.code if till else None, "expiresAt": iso(s.expires_at), "paidAt": iso(s.paid_at),
            "merchantFee": str(s.merchant_fee), "netAmount": str(s.net_to_merchant) if s.net_to_merchant is not None else None,
            "refundedAmount": str(s.refunded_amount), "failureReason": s.failure_reason, "createdAt": iso(s.created_at),
            "settlementReference": str(s.journal_entry_id) if s.journal_entry_id else None}


async def merchant_view(db: AsyncSession, s: PosPaymentSession, *, with_qr: bool = False) -> dict:
    out = session_dict(s, await db.get(PosStore, s.store_id), await db.get(PosTerminal, s.terminal_id))
    if with_qr and s.status in PAYABLE:
        out["qrPayload"] = qr_payload(s.reference)
    return out


# ─── customer: scan, quote, pay ────────────────────────────────────────────


async def _by_reference(db: AsyncSession, reference: str, *, lock: bool = False) -> PosPaymentSession:
    q = select(PosPaymentSession).where(PosPaymentSession.reference == reference)
    s = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if s is None:
        raise ApiError("This checkout code isn't valid", status_code=404)
    if s.mode == "test" and get_settings().is_production:
        raise ApiError("This is a sandbox checkout code", status_code=400)
    return s


async def quote(db: AsyncSession, s: PosPaymentSession, merchant: Merchant, card: WalletCard) -> dict:
    """What paying this checkout from `card` costs, shown to the customer before they authorise."""
    from app.ledger import funds

    cfee = (await fees.compute(db, "pos_customer_fee", s.amount, currency=s.currency, country=merchant.country_code,
                               merchant_category=str(merchant.business_type))).fee
    total = s.amount + cfee
    out = {"cardId": str(card.id), "walletCurrency": card.currency, "title": card.title, "customerFee": str(cfee),
           "checkoutTotal": str(total), "rate": None, "spreadPct": None, "debitAmount": None, "eligible": False,
           "reason": None}
    if card.frozen or card.blocked or card.flagged:
        out["reason"] = "This wallet is restricted"
        return out
    if card.currency == s.currency:
        debit, rate = total, None
    else:
        from app.services import swap_service

        try:
            q = await swap_service.quote_for_target(db, card.currency, s.currency, total)
        except ApiError:
            out["reason"] = f"No {card.currency}→{s.currency} conversion available right now"
            return out
        debit, rate = q.amount, q.rate
        out["spreadPct"] = str(q.spread_pct)  # the conversion margin, shown with the rate (1 wallet unit = rate)
    available = await funds.available(db, card)
    out.update({"debitAmount": str(debit), "rate": str(rate) if rate else None, "available": str(available)})
    if available < debit:
        out["reason"] = "Not enough balance in this wallet"
        return out
    out["eligible"] = True
    return out


async def scan(db: AsyncSession, user: User, payload: str) -> dict:
    reference = parse_qr(payload)
    s = await _by_reference(db, reference, lock=True)
    await _expire_if_due(db, s)
    if s.status in PAID:
        raise ApiError("This checkout is already paid" if s.payer_user_id != user.id else "You've already paid this",
                       status_code=409)
    if s.status not in PAYABLE:
        raise ApiError({"expired": "This checkout code has expired. Ask the cashier for a new one.",
                        "cancelled": "The cashier cancelled this payment."}.get(s.status, f"This payment is {s.status}"),
                       status_code=409)
    merchant = await db.get(Merchant, s.merchant_id)
    assert merchant is not None
    if s.status == "qr_generated":
        s.status, s.opened_at = "pending_customer", datetime.now(UTC)
        await _emit(db, s, "pos.payment.pending")
    cards = (await db.execute(select(WalletCard).where(WalletCard.user_id == user.id)
                              .order_by(WalletCard.is_default.desc(), WalletCard.created_at))).scalars().all()
    store, till = await db.get(PosStore, s.store_id), await db.get(PosTerminal, s.terminal_id)
    return {"transactionId": s.reference, "merchantName": merchant.business_name,
            "storeName": store.name if store else None, "storeCity": store.city if store else None,
            "till": (till.label or till.code) if till else None, "description": s.description,
            "amount": str(s.amount), "currency": s.currency, "expiresAt": s.expires_at.isoformat(),
            "sandbox": s.mode == "test", "options": [await quote(db, s, merchant, c) for c in cards]}


async def pay(db: AsyncSession, user: User, *, reference: str, card_id: str, expected_debit: str | None) -> dict:
    from app.ledger import funds
    from app.models.enums import (
        MerchantTransactionStatus,
        MerchantTransactionType,
        NotificationType,
        TransactionType,
    )
    from app.models.merchant import MerchantTransaction
    from app.models.wallet import Transaction
    from app.services import notification_service

    s = await _by_reference(db, reference, lock=True)
    if s.status in PAID and s.payer_user_id == user.id:
        return await customer_view(db, s)  # a repeated tap: the same answer, never a second debit
    await _expire_if_due(db, s)
    if s.status not in PAYABLE:
        raise ApiError({"expired": "This checkout code has expired. Ask the cashier for a new one.",
                        "cancelled": "The cashier cancelled this payment.",
                        "successful": "This checkout is already paid."}.get(s.status, f"This payment is {s.status}"),
                       status_code=409)
    merchant = await db.get(Merchant, s.merchant_id)
    assert merchant is not None
    await _usable_integration(db, merchant, s.mode)
    if user.frozen or user.deleted_at is not None:
        raise ApiError("Your account is restricted", status_code=403)
    try:
        card = (await db.execute(select(WalletCard).where(WalletCard.id == uuid.UUID(card_id),
                                                          WalletCard.user_id == user.id).with_for_update())
                ).scalar_one_or_none()
    except ValueError:
        card = None
    if card is None:
        raise ApiError("Wallet not found", status_code=404)
    q = await quote(db, s, merchant, card)
    if not q["eligible"]:
        raise ApiError(q["reason"] or "This wallet can't pay this checkout", status_code=409)
    if expected_debit is not None and Decimal(str(expected_debit)) != Decimal(q["debitAmount"]):
        raise ApiError("The amount to pay changed (exchange rate). Review it and confirm again.", status_code=409)

    cfee = Decimal(q["customerFee"])
    total = s.amount + cfee
    mfee = (await fees.compute(db, "pos_payment", s.amount, currency=s.currency, country=merchant.country_code,
                               merchant_category=str(merchant.business_type))).fee
    mfee = min(mfee, s.amount)
    if card.currency == s.currency:
        await funds.require(db, card, total, what="pay at this checkout")
        legs = [posting.debit(await ledger_accounts.wallet_account(db, card), total)]
        rate = None
    else:
        from app.services import swap_service

        fxq = await swap_service.quote_for_target(db, card.currency, s.currency, total)
        await funds.require(db, card, fxq.amount, what="pay at this checkout")
        legs = await swap_service.fx_legs(db, fxq, source=card)
        rate = fxq.rate
    legs.append(posting.credit(await ledger_accounts.merchant_account(db, merchant, s.currency), s.amount - mfee))
    if mfee > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_MERCHANT_FEES", s.currency), mfee))
    if cfee > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_POS_CUSTOMER_FEES", s.currency), cfee))
    store, till = await db.get(PosStore, s.store_id), await db.get(PosTerminal, s.terminal_id)
    entry = await posting.post(
        db, kind="pos_payment", description=f"POS Connect payment {s.reference} at {merchant.business_name}",
        legs=legs, details={"pos_session": s.reference, "merchant_id": str(merchant.id), "payer_id": str(user.id),
                            "payer_card_id": str(card.id), "store": store.code if store else None,
                            "terminal": till.code if till else None, "merchant_reference": s.merchant_reference,
                            "merchant_fee": str(mfee), "customer_fee": str(cfee), "fx_rate": str(rate) if rate else None,
                            "mode": s.mode})
    now = datetime.now(UTC)
    s.status, s.paid_at, s.payer_user_id, s.payer_card_id = "successful", now, user.id, card.id
    s.debit_currency, s.debit_amount, s.fx_rate = card.currency, Decimal(q["debitAmount"]), rate
    s.customer_fee, s.merchant_fee, s.net_to_merchant, s.journal_entry_id = cfee, mfee, s.amount - mfee, entry.id
    db.add(MerchantTransaction(merchant_id=merchant.id, payer_id=user.id, payer_name=user.name or "BukkaPay customer",
                               amount=s.amount, type=MerchantTransactionType.PAYMENT,
                               status=MerchantTransactionStatus.COMPLETED,
                               reference=f"{s.merchant_reference} · {s.reference}"))
    db.add(Transaction(user_id=user.id, card_id=card.id, category="merchant", type=TransactionType.DEBIT, icon="store",
                       title=f"Paid {merchant.business_name}" + (f" · {store.name}" if store else ""),
                       amount=Decimal(q["debitAmount"])))
    await notification_service.create_notification(
        db, user.id, NotificationType.SUCCESS, "Payment successful",
        f"{s.currency} {s.amount:,.2f} to {merchant.business_name}" + (f" ({store.name})" if store else "") +
        (f", {card.currency} {Decimal(q['debitAmount']):,.2f} from your wallet" if rate else "") + ".")
    await _emit(db, s, "pos.payment.succeeded", {"ledgerReference": entry.reference})
    from app.network import compliance

    await compliance.evaluate(db, user=user, amount=s.amount, currency=s.currency, kind="merchant_payment",
                              reference=entry.reference)
    await db.flush()
    return await customer_view(db, s)


async def customer_view(db: AsyncSession, s: PosPaymentSession) -> dict:
    merchant = await db.get(Merchant, s.merchant_id)
    store = await db.get(PosStore, s.store_id)
    return {"transactionId": s.reference, "status": s.status, "merchantName": merchant.business_name if merchant else None,
            "storeName": store.name if store else None, "amount": str(s.amount), "currency": s.currency,
            "debitAmount": str(s.debit_amount) if s.debit_amount is not None else None,
            "debitCurrency": s.debit_currency, "fxRate": str(s.fx_rate) if s.fx_rate else None,
            "customerFee": str(s.customer_fee), "paidAt": s.paid_at.isoformat() if s.paid_at else None,
            "refundedAmount": str(s.refunded_amount)}


async def customer_status(db: AsyncSession, user: User, reference: str) -> dict:
    s = await _by_reference(db, reference)
    if s.payer_user_id not in (None, user.id):
        raise ApiError("Not found", status_code=404)
    await _expire_if_due(db, s)
    return await customer_view(db, s)


# ─── refunds ───────────────────────────────────────────────────────────────


async def refund(db: AsyncSession, merchant: Merchant, *, idempotency_key: str | None, body: dict, by: str) -> PosRefund:
    """Full or partial refund of a paid session, from the merchant's balance back to the customer's wallet in the
    checkout currency. The merchant fee and any customer fee are not returned (published fee policy); the refund
    fails — and is recorded as failed — if the merchant's balance can't cover it."""
    from app.models.enums import NotificationType, TransactionType
    from app.models.wallet import Transaction
    from app.services import notification_service

    key = (idempotency_key or "").strip()
    if not key or len(key) > 120:
        raise ApiError("An Idempotency-Key header is required", status_code=400)
    existing = (await db.execute(select(PosRefund).where(PosRefund.merchant_id == merchant.id,
                                                         PosRefund.idempotency_key == key))).scalar_one_or_none()
    if existing is not None:
        return existing
    s = await get_for_merchant(db, merchant, str(body.get("transactionId") or ""), lock=True)
    if s.status not in ("successful", "partially_refunded"):
        raise ApiError(f"This transaction is {s.status} and can't be refunded", status_code=409)
    try:
        amount = Decimal(str(body.get("amount") if body.get("amount") is not None else s.amount - s.refunded_amount))
    except Exception:  # noqa: BLE001
        raise ApiError("amount must be a decimal string", status_code=422) from None
    left = s.amount - s.refunded_amount
    if amount <= 0 or amount != amount.quantize(Decimal("0.01")) or amount > left:
        raise ApiError(f"Refund between 0.01 and {s.currency} {left}", status_code=422)
    r = PosRefund(reference="posr_" + secrets.token_urlsafe(16), session_id=s.id, merchant_id=merchant.id,
                  idempotency_key=key, amount=amount, currency=s.currency, reason=(body.get("reason") or "")[:500] or None,
                  status="failed", requested_by=by[:80], details={})
    target = (await db.execute(select(WalletCard).where(WalletCard.user_id == s.payer_user_id,
                                                        WalletCard.currency == s.currency)
                               .order_by(WalletCard.is_default.desc()))).scalars().first()
    if target is None:
        r.failure_reason = f"The customer has no {s.currency} wallet to receive the refund; contact BukkaPay support"
    else:
        try:
            async with db.begin_nested():
                entry = await posting.post(db, kind="pos_refund", description=f"POS Connect refund {r.reference}",
                                           legs=[posting.debit(await ledger_accounts.merchant_account(db, merchant, s.currency), amount),
                                                 posting.credit(await ledger_accounts.wallet_account(db, target), amount)],
                                           details={"pos_session": s.reference, "refund": r.reference,
                                                    "merchant_id": str(merchant.id)})
                r.status, r.journal_entry_id = "successful", entry.id
        except (ApiError, posting.LedgerError, DBAPIError) as e:
            r.failure_reason = ("The merchant's BukkaPay balance doesn't cover this refund"
                                if "balance" in str(e).lower() or "negative" in str(e).lower() else str(e)[:300])
    db.add(r)
    await db.flush()
    if r.status == "successful" and target is not None:
        s.refunded_amount += amount
        s.status = "refunded" if s.refunded_amount >= s.amount else "partially_refunded"
        db.add(Transaction(user_id=target.user_id, card_id=target.id, category="refund", type=TransactionType.CREDIT,
                           icon="rotate-ccw", title=f"Refund from {merchant.business_name}", amount=amount))
        await notification_service.create_notification(db, target.user_id, NotificationType.SUCCESS, "Refund received",
                                                        f"{s.currency} {amount:,.2f} from {merchant.business_name}.")
        await _emit(db, s, "pos.refund.succeeded", {"refundId": r.reference, "refundAmount": str(amount)})
    else:
        await _emit(db, s, "pos.refund.failed", {"refundId": r.reference, "refundAmount": str(amount),
                                                 "refundFailure": r.failure_reason})
    await db.flush()
    return r


def refund_dict(r: PosRefund, s: PosPaymentSession | None = None) -> dict:
    return {"refundId": r.reference, "transactionId": s.reference if s else None, "amount": str(r.amount),
            "currency": r.currency, "status": r.status, "reason": r.reason, "failureReason": r.failure_reason,
            "createdAt": r.created_at.isoformat() if r.created_at else None}
