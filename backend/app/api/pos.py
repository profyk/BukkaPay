"""POS Connect routes (app.pos.service). Merchant-presented dynamic QR only.

Merchant POS API — API key (Authorization: Bearer bkp_…), Idempotency-Key on every POST. Served at /api/v1/pos/…
(app.main rewrites /api/v1/* to /api/*; declared below as /api/pos/…):
    POST /api/v1/pos/transactions                   pos:write   create a checkout payment → QR payload
    POST /api/v1/pos/transactions/{id}/qr           pos:write   the (same) QR for a payable payment
    GET  /api/v1/pos/transactions/{id}              pos:read    authoritative status (webhook fallback)
    POST /api/v1/pos/transactions/{id}/cancel       pos:write   cancel before payment
    POST /api/v1/pos/refunds                        pos:refund  full / partial refund
Customer app (signed in):
    POST /api/pos/scan                              the checkout behind a scanned code, with wallet options
    POST /api/pos/pay                               authorise (PIN / biometric) and pay
    GET  /api/pos/payments/{id}
Merchant dashboard (signed-in merchant team):
    GET  /api/merchants/{id}/pos                    integration, stores, tills
    POST /api/merchants/{id}/pos/apply              apply for POS Connect
    POST /api/merchants/{id}/pos/stores, …/stores/{store_id}/terminals, PATCH …/stores/{id}, …/terminals/{id}
    GET  /api/merchants/{id}/pos/transactions       payments (and refunds)
    POST /api/merchants/{id}/pos/refunds            refund from the dashboard (PIN)
    GET  /api/merchants/{id}/pos/settlement         gross / fees / refunds / net per day and currency
Admin: /api/admin/pos/… (app.api.admin.pos).
"""
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_current_user_id
from app.api.developer import api_key
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.merchants import webhooks_out
from app.models.merchant import Merchant
from app.models.platform import MerchantApiKey
from app.models.pos import PosIntegration, PosPaymentSession, PosRefund, PosStore, PosTerminal
from app.models.user import User
from app.pos import service as pos
from app.schemas.base import CamelModel

router = APIRouter(tags=["pos-connect"])
LIMIT = [Depends(rate_limit("pos-api", 300, 60))]


async def _key_mode(db: AsyncSession, request: Request) -> str:
    key = await db.get(MerchantApiKey, request.state.api_key_id)
    return (key.mode if key is not None else None) or "live"


# ─── merchant POS API ──────────────────────────────────────────────────────


@router.post("/api/pos/transactions", status_code=201, dependencies=LIMIT)
async def create_transaction(request: Request, body: dict, merchant: Merchant = Depends(api_key("pos:write")),
                             idempotency_key: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    s, _created = await pos.create_session(db, merchant, mode=await _key_mode(db, request),
                                           idempotency_key=idempotency_key, body=body)
    return await pos.merchant_view(db, s, with_qr=True)


@router.post("/api/pos/transactions/{reference}/qr", dependencies=LIMIT)
async def transaction_qr(reference: str, merchant: Merchant = Depends(api_key("pos:write")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    return await pos.merchant_view(db, await pos.qr_for(db, merchant, reference), with_qr=True)


@router.get("/api/pos/transactions/{reference}", dependencies=LIMIT)
async def transaction_status(reference: str, merchant: Merchant = Depends(api_key("pos:read")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    return await pos.merchant_view(db, await pos.get_for_merchant(db, merchant, reference))


@router.post("/api/pos/transactions/{reference}/cancel", dependencies=LIMIT)
async def transaction_cancel(reference: str, merchant: Merchant = Depends(api_key("pos:write")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    return await pos.merchant_view(db, await pos.cancel(db, merchant, reference))


@router.post("/api/pos/refunds", status_code=201, dependencies=LIMIT)
async def create_refund(request: Request, body: dict, merchant: Merchant = Depends(api_key("pos:refund")),
                        idempotency_key: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    r = await pos.refund(db, merchant, idempotency_key=idempotency_key, body=body,
                         by=f"api_key:{request.state.api_key_prefix}")
    return pos.refund_dict(r, await db.get(PosPaymentSession, r.session_id))


# ─── customer app ──────────────────────────────────────────────────────────


class ScanIn(CamelModel):
    payload: str


@router.post("/api/pos/scan", dependencies=[Depends(rate_limit("pos-scan", 60, 600))])
async def scan(body: ScanIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await pos.scan(db, user, body.payload)


class PayIn(CamelModel):
    transaction_id: str
    card_id: str
    pin: str | None = None
    expected_debit: str | None = None


@router.post("/api/pos/pay", dependencies=[Depends(rate_limit("pos-pay", 30, 600))])
async def pay(body: PayIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import pin_service

    await pin_service.verify_pin(db, user.id, body.pin)
    return await pos.pay(db, user, reference=body.transaction_id, card_id=body.card_id,
                         expected_debit=body.expected_debit)


@router.get("/api/pos/payments/{reference}")
async def payment_status(reference: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await pos.customer_status(db, user, reference)


# ─── merchant dashboard ────────────────────────────────────────────────────


async def _merchant(db: AsyncSession, merchant_id: str, user_id, capability: str) -> Merchant:
    from app.api.merchant_platform import merchant_access

    merchant, _role = await merchant_access(db, merchant_id, user_id, capability)
    return merchant


def _integration_dict(i: PosIntegration | None) -> dict | None:
    if i is None:
        return None
    return {"id": str(i.id), "status": i.status, "adapter": i.adapter, "posVendor": i.pos_vendor,
            "allowedCurrencies": i.allowed_currencies, "perPaymentLimit": str(i.per_payment_limit) if i.per_payment_limit is not None else None,
            "dailyLimit": str(i.daily_limit) if i.daily_limit is not None else None, "qrTtlSeconds": i.qr_ttl_seconds,
            "statusReason": i.status_reason, "approvedAt": i.approved_at.isoformat() if i.approved_at else None}


async def _stores(db: AsyncSession, merchant_id) -> list[dict]:
    stores = (await db.execute(select(PosStore).where(PosStore.merchant_id == merchant_id).order_by(PosStore.name))).scalars().all()
    out = []
    for st in stores:
        tills = (await db.execute(select(PosTerminal).where(PosTerminal.store_id == st.id).order_by(PosTerminal.code))).scalars().all()
        out.append({"id": str(st.id), "code": st.code, "name": st.name, "address": st.address, "city": st.city,
                    "country": st.country, "status": st.status,
                    "terminals": [{"id": str(t.id), "code": t.code, "label": t.label, "status": t.status,
                                   "lastSeenAt": t.last_seen_at.isoformat() if t.last_seen_at else None} for t in tills]})
    return out


@router.get("/api/merchants/{merchant_id}/pos")
async def pos_overview(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "view")
    return {"integration": _integration_dict(await pos.integration(db, m)), "stores": await _stores(db, m.id),
            "webhookEvents": [e for e in webhooks_out.EVENTS if e.startswith("pos.")]}


class ApplyIn(CamelModel):
    pos_vendor: str | None = None
    currencies: list[str] = []


@router.post("/api/merchants/{merchant_id}/pos/apply", status_code=201)
async def pos_apply(merchant_id: str, body: ApplyIn, user_id=Depends(get_current_user_id),
                    db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "settings")
    if m.kyb_status != "approved":
        raise ApiError("Complete business verification before applying for POS Connect", status_code=409)
    i = await pos.integration(db, m)
    if i is None:
        i = PosIntegration(merchant_id=m.id, status="pending_approval", adapter="rest", qr_ttl_seconds=180)
        db.add(i)
    elif i.status in ("active", "suspended"):
        raise ApiError(f"POS Connect is already {i.status}", status_code=409)
    i.status, i.applied_by = "pending_approval", user_id
    from app.core import sandbox

    if sandbox.enabled():  # the sandbox approves at once: test keys, test money
        i.status, i.approved_by, i.approved_at = "active", "sandbox", datetime.now(UTC)
        i.status_reason = "Approved automatically in the sandbox"
    i.pos_vendor = (body.pos_vendor or "")[:200] or None
    i.allowed_currencies = sorted({c.upper()[:3] for c in body.currencies if len(c) == 3}) or [m.settlement_currency]
    await db.flush()
    return _integration_dict(i) or {}


class StoreIn(CamelModel):
    code: str
    name: str
    address: str | None = None
    city: str | None = None
    country: str | None = None


@router.post("/api/merchants/{merchant_id}/pos/stores", status_code=201)
async def add_store(merchant_id: str, body: StoreIn, user_id=Depends(get_current_user_id),
                    db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "settings")
    code = body.code.strip()[:40]
    if not code or not body.name.strip():
        raise ApiError("A store needs your store code and a name")
    if (await db.execute(select(PosStore.id).where(PosStore.merchant_id == m.id, PosStore.code == code))).first():
        raise ApiError("You already have a store with this code", status_code=409)
    st = PosStore(merchant_id=m.id, code=code, name=body.name.strip()[:200], address=body.address, city=body.city,
                  country=(body.country or m.country_code or "ZA").upper()[:2], status="active")
    db.add(st)
    await db.flush()
    return {"id": str(st.id), "code": st.code}


class TerminalIn(CamelModel):
    code: str
    label: str | None = None


@router.post("/api/merchants/{merchant_id}/pos/stores/{store_id}/terminals", status_code=201)
async def add_terminal(merchant_id: str, store_id: str, body: TerminalIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "settings")
    try:
        st = await db.get(PosStore, uuid.UUID(store_id))
    except ValueError:
        st = None
    if st is None or st.merchant_id != m.id:
        raise ApiError("Store not found", status_code=404)
    code = body.code.strip()[:40]
    if not code:
        raise ApiError("A till needs its code")
    if (await db.execute(select(PosTerminal.id).where(PosTerminal.store_id == st.id, PosTerminal.code == code))).first():
        raise ApiError("This store already has a till with this code", status_code=409)
    t = PosTerminal(merchant_id=m.id, store_id=st.id, code=code, label=(body.label or "")[:80] or None, status="active")
    db.add(t)
    await db.flush()
    return {"id": str(t.id), "code": t.code}


class StatusIn(CamelModel):
    status: str


@router.patch("/api/merchants/{merchant_id}/pos/stores/{store_id}")
async def store_status(merchant_id: str, store_id: str, body: StatusIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "settings")
    try:
        st = await db.get(PosStore, uuid.UUID(store_id))
    except ValueError:
        st = None
    if st is None or st.merchant_id != m.id:
        raise ApiError("Store not found", status_code=404)
    if body.status not in ("active", "suspended", "closed"):
        raise ApiError("status is active, suspended or closed")
    st.status = body.status
    return {"id": str(st.id), "status": st.status}


@router.patch("/api/merchants/{merchant_id}/pos/terminals/{terminal_id}")
async def terminal_status(merchant_id: str, terminal_id: str, body: StatusIn, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "settings")
    try:
        t = await db.get(PosTerminal, uuid.UUID(terminal_id))
    except ValueError:
        t = None
    if t is None or t.merchant_id != m.id:
        raise ApiError("Till not found", status_code=404)
    if body.status not in ("active", "suspended", "retired"):
        raise ApiError("status is active, suspended or retired")
    t.status = body.status
    return {"id": str(t.id), "status": t.status}


@router.get("/api/merchants/{merchant_id}/pos/transactions")
async def merchant_transactions(merchant_id: str, status: str | None = Query(default=None), q: str | None = Query(default=None),
                                user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    m = await _merchant(db, merchant_id, user_id, "view")
    stmt = select(PosPaymentSession).where(PosPaymentSession.merchant_id == m.id)
    if status:
        stmt = stmt.where(PosPaymentSession.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(PosPaymentSession.reference.ilike(like) | PosPaymentSession.merchant_reference.ilike(like))
    rows = (await db.execute(stmt.order_by(PosPaymentSession.created_at.desc()).limit(300))).scalars().all()
    refunds = (await db.execute(select(PosRefund).where(PosRefund.merchant_id == m.id)
                                .order_by(PosRefund.created_at.desc()).limit(300))).scalars().all()
    by_session = {s.id: s for s in rows}
    return {"transactions": [await pos.merchant_view(db, s) for s in rows],
            "refunds": [pos.refund_dict(r, by_session.get(r.session_id)) for r in refunds]}


class DashboardRefundIn(CamelModel):
    transaction_id: str
    amount: str | None = None
    reason: str | None = None
    pin: str | None = None


@router.post("/api/merchants/{merchant_id}/pos/refunds", status_code=201)
async def dashboard_refund(merchant_id: str, body: DashboardRefundIn, user_id=Depends(get_current_user_id),
                           idempotency_key: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import pin_service

    m = await _merchant(db, merchant_id, user_id, "refund")
    await pin_service.verify_pin(db, user_id, body.pin)
    r = await pos.refund(db, m, idempotency_key=idempotency_key,
                         body={"transactionId": body.transaction_id, "amount": body.amount, "reason": body.reason},
                         by=f"user:{user_id}")
    return pos.refund_dict(r, await db.get(PosPaymentSession, r.session_id))


@router.get("/api/merchants/{merchant_id}/pos/settlement")
async def settlement_report(merchant_id: str, period_start: date = Query(...), period_end: date = Query(...),
                            user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """Per day and currency: gross, merchant fees, refunds and the net added to the merchant's BukkaPay balance (the
    payable). Payouts of that balance to the bank are separate settlement transactions (Settlements page)."""
    m = await _merchant(db, merchant_id, user_id, "finance")
    a = datetime.combine(period_start, time.min, UTC)
    b = datetime.combine(period_end + timedelta(days=1), time.min, UTC)
    day = func.date_trunc("day", PosPaymentSession.paid_at)
    rows = (await db.execute(select(day, PosPaymentSession.currency, func.count(), func.sum(PosPaymentSession.amount),
                                    func.sum(PosPaymentSession.merchant_fee))
                             .where(PosPaymentSession.merchant_id == m.id, PosPaymentSession.mode == "live",
                                    PosPaymentSession.paid_at >= a, PosPaymentSession.paid_at < b)
                             .group_by(day, PosPaymentSession.currency).order_by(day))).all()
    rday = func.date_trunc("day", PosRefund.created_at)
    refunds = {(d.date(), c): Decimal(v or 0) for d, c, v in (await db.execute(
        select(rday, PosRefund.currency, func.sum(PosRefund.amount)).where(
            PosRefund.merchant_id == m.id, PosRefund.status == "successful", PosRefund.created_at >= a,
            PosRefund.created_at < b).group_by(rday, PosRefund.currency))).all()}
    out = []
    for d, ccy, n, gross, fee in rows:
        ref = refunds.pop((d.date(), ccy), Decimal(0))
        out.append({"date": d.date().isoformat(), "currency": ccy, "payments": n, "gross": f"{Decimal(gross):.2f}",
                    "fees": f"{Decimal(fee or 0):.2f}", "refunds": f"{ref:.2f}",
                    "net": f"{Decimal(gross) - Decimal(fee or 0) - ref:.2f}"})
    for (d2, ccy), ref in refunds.items():
        out.append({"date": d2.isoformat(), "currency": ccy, "payments": 0, "gross": "0.00", "fees": "0.00",
                    "refunds": f"{ref:.2f}", "net": f"{-ref:.2f}"})
    return {"days": sorted(out, key=lambda r: (r["date"], r["currency"])),
            "note": "Net is credited to your BukkaPay merchant balance when each payment succeeds; bank payouts of "
                    "that balance appear under Settlements."}
