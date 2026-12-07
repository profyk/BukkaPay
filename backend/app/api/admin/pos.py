"""Admin: POS Connect management — integrations (approve, suspend, limits, currencies), overview per currency
(never summed across currencies), transactions. Webhook deliveries and replays: the Developer Platform page."""
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.errors import ApiError
from app.db.deps import get_db
from app.models.merchant import Merchant
from app.models.pos import PosIntegration, PosPaymentSession, PosRefund, PosStore, PosTerminal
from app.pos import service as pos

router = APIRouter(prefix="/pos", tags=["admin-pos"])


def _window(start: date | None, end: date | None) -> tuple[datetime, datetime]:
    end = end or date.today()
    start = start or end - timedelta(days=30)
    return datetime.combine(start, time.min, UTC), datetime.combine(end + timedelta(days=1), time.min, UTC)


@router.get("/overview")
async def overview(period_start: date | None = Query(default=None), period_end: date | None = Query(default=None),
                   mode: str = Query(default="live"), _=Depends(require("merchants.view")),
                   db: AsyncSession = Depends(get_db)) -> dict:
    a, b = _window(period_start, period_end)
    base = (PosPaymentSession.created_at >= a, PosPaymentSession.created_at < b, PosPaymentSession.mode == mode)
    by = (await db.execute(select(PosPaymentSession.currency, PosPaymentSession.status, func.count(),
                                  func.coalesce(func.sum(PosPaymentSession.amount), 0),
                                  func.coalesce(func.sum(PosPaymentSession.merchant_fee), 0),
                                  func.coalesce(func.sum(PosPaymentSession.customer_fee), 0))
                           .where(*base).group_by(PosPaymentSession.currency, PosPaymentSession.status))).all()
    currencies: dict[str, dict] = {}
    for ccy, status, n, amount, mfee, cfee in by:
        c = currencies.setdefault(ccy, {"count": 0, "successful": 0, "failed": 0, "pending": 0, "expired": 0,
                                        "cancelled": 0, "value": Decimal(0), "merchantFees": Decimal(0),
                                        "customerFees": Decimal(0)})
        c["count"] += n
        if status in pos.PAID:
            c["successful"] += n
            c["value"] += Decimal(amount)
            c["merchantFees"] += Decimal(mfee)
            c["customerFees"] += Decimal(cfee)
        elif status in pos.PAYABLE:
            c["pending"] += n
        elif status in ("failed", "expired", "cancelled"):
            c[status] += n
    refunds = dict((await db.execute(select(PosRefund.currency, func.coalesce(func.sum(PosRefund.amount), 0))
                                      .where(PosRefund.status == "successful", PosRefund.created_at >= a,
                                             PosRefund.created_at < b).group_by(PosRefund.currency))).all())
    from app.models.developer import WebhookDelivery

    hooks = dict((await db.execute(select(WebhookDelivery.status, func.count()).where(
        WebhookDelivery.event_type.like("pos.%"), WebhookDelivery.created_at >= a, WebhookDelivery.created_at < b)
        .group_by(WebhookDelivery.status))).all())
    return {
        "byCurrency": {k: {**v, "value": f"{v['value']:.2f}", "merchantFees": f"{v['merchantFees']:.2f}",
                           "customerFees": f"{v['customerFees']:.2f}",
                           "refunds": f"{Decimal(refunds.get(k, 0)):.2f}"} for k, v in currencies.items()},
        "integrations": dict((await db.execute(select(PosIntegration.status, func.count())
                                                .group_by(PosIntegration.status))).all()),
        "activeStores": (await db.execute(select(func.count()).select_from(PosStore).where(PosStore.status == "active"))).scalar_one(),
        "activeTerminals": (await db.execute(select(func.count()).select_from(PosTerminal)
                                             .where(PosTerminal.status == "active"))).scalar_one(),
        "webhooks": hooks,
    }


@router.get("/integrations")
async def integrations(status: str | None = Query(default=None), _=Depends(require("merchants.view")),
                       db: AsyncSession = Depends(get_db)) -> list[dict]:
    q = select(PosIntegration, Merchant).join(Merchant, Merchant.id == PosIntegration.merchant_id)
    if status:
        q = q.where(PosIntegration.status == status)
    out = []
    for i, m in (await db.execute(q.order_by(PosIntegration.created_at.desc()))).all():
        stores = (await db.execute(select(func.count()).select_from(PosStore).where(PosStore.merchant_id == m.id))).scalar_one()
        tills = (await db.execute(select(func.count()).select_from(PosTerminal).where(PosTerminal.merchant_id == m.id))).scalar_one()
        out.append({"id": str(i.id), "merchantId": str(m.id), "merchant": m.business_name, "kybStatus": m.kyb_status,
                    "status": i.status, "posVendor": i.pos_vendor, "adapter": i.adapter,
                    "allowedCurrencies": i.allowed_currencies, "qrTtlSeconds": i.qr_ttl_seconds,
                    "perPaymentLimit": str(i.per_payment_limit) if i.per_payment_limit is not None else None,
                    "dailyLimit": str(i.daily_limit) if i.daily_limit is not None else None,
                    "stores": stores, "terminals": tills, "statusReason": i.status_reason,
                    "approvedBy": i.approved_by, "approvedAt": i.approved_at.isoformat() if i.approved_at else None})
    return out


@router.patch("/integrations/{integration_id}")
async def update_integration(integration_id: str, body: dict, ctx: AdminContext = Depends(require("merchants.manage")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    try:
        i = await db.get(PosIntegration, uuid.UUID(integration_id), with_for_update=True)
    except ValueError:
        i = None
    if i is None:
        raise ApiError("Integration not found", status_code=404)
    who = str(ctx.admin.id) if ctx.admin else "master-key"
    status = body.get("status")
    if status:
        if status not in ("active", "suspended", "rejected", "pending_approval"):
            raise ApiError("Unknown status")
        if status in ("suspended", "rejected") and not (body.get("reason") or "").strip():
            raise ApiError("Give the reason (shown to the merchant)")
        if status == "active":
            m = await db.get(Merchant, i.merchant_id)
            if m is None or m.kyb_status != "approved":
                raise ApiError("The merchant's business verification isn't approved", status_code=409)
            i.approved_by, i.approved_at = who, datetime.now(UTC)
        i.status, i.status_reason = status, (body.get("reason") or "").strip()[:500] or None
    if "allowedCurrencies" in body:
        i.allowed_currencies = sorted({str(c).upper()[:3] for c in body["allowedCurrencies"] or [] if len(str(c)) == 3})
    for key, attr in (("perPaymentLimit", "per_payment_limit"), ("dailyLimit", "daily_limit")):
        if key in body:
            setattr(i, attr, Decimal(str(body[key])) if body[key] not in (None, "") else None)
    if "qrTtlSeconds" in body:
        ttl = int(body["qrTtlSeconds"])
        if not 30 <= ttl <= 900:
            raise ApiError("QR lifetime must be 30–900 seconds")
        i.qr_ttl_seconds = ttl
    await db.flush()
    return {"id": str(i.id), "status": i.status}


@router.get("/transactions")
async def transactions(status: str | None = Query(default=None), merchant_id: str | None = Query(default=None),
                       currency: str | None = Query(default=None), mode: str = Query(default="live"),
                       q: str | None = Query(default=None), _=Depends(require("transactions.view")),
                       db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(PosPaymentSession, Merchant.business_name).join(Merchant, Merchant.id == PosPaymentSession.merchant_id) \
        .where(PosPaymentSession.mode == mode)
    if status:
        stmt = stmt.where(PosPaymentSession.status == status)
    if currency:
        stmt = stmt.where(PosPaymentSession.currency == currency.upper())
    if merchant_id:
        try:
            stmt = stmt.where(PosPaymentSession.merchant_id == uuid.UUID(merchant_id))
        except ValueError as e:
            raise ApiError("Unknown merchant") from e
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(PosPaymentSession.reference.ilike(like) | PosPaymentSession.merchant_reference.ilike(like))
    rows = (await db.execute(stmt.order_by(PosPaymentSession.created_at.desc()).limit(300))).all()
    out = []
    for s, name in rows:
        v = await pos.merchant_view(db, s)
        v.update({"merchant": name, "debitCurrency": s.debit_currency,
                  "debitAmount": str(s.debit_amount) if s.debit_amount is not None else None,
                  "fxRate": str(s.fx_rate) if s.fx_rate else None, "customerFee": str(s.customer_fee),
                  "payerUserId": str(s.payer_user_id) if s.payer_user_id else None})
        out.append(v)
    return out
