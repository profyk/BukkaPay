"""Developer platform routes.

Dashboard (signed-in staff with the `developer` role): /api/merchants/{id}/developer…
Merchant API (API key, per-route scope):           /api/merchant-api/…
Admin:                                             /api/admin/developer/…
"""
import uuid

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.commerce import marketplace, subscriptions
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.developer import service as dev
from app.merchants import webhooks_out
from app.models.commerce import (
    MarketplaceOrder,
    MarketplacePlan,
    MarketplaceProduct,
    Subscription,
    SubscriptionInvoice,
)
from app.models.merchant import Merchant, MerchantTransaction
from app.models.platform import MerchantApiKey, MerchantWebhookEndpoint
from app.schemas.base import CamelModel

router = APIRouter(prefix="/api", tags=["developer"])
admin_router = APIRouter(tags=["admin-developer"])


# ─── dashboard ──────────────────────────────────────────────────────────────


@router.get("/merchants/{merchant_id}/developer")
async def portal(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    keys = (await db.execute(select(MerchantApiKey).where(MerchantApiKey.merchant_id == merchant.id)
                             .order_by(MerchantApiKey.created_at.desc()))).scalars().all()
    endpoints = (await db.execute(select(MerchantWebhookEndpoint).where(
        MerchantWebhookEndpoint.merchant_id == merchant.id))).scalars().all()
    return {
        "scopes": [{"scope": k, "description": v} for k, v in dev.SCOPES.items()],
        "events": list(webhooks_out.EVENTS), "testKeysAvailable": not get_settings().is_production,
        "apiBaseUrl": get_settings().api_base_url.rstrip("/") + "/api/merchant-api",
        "keys": [dev.present_key(k) for k in keys],
        "endpoints": [{"id": str(e.id), "url": e.url, "events": e.events, "active": e.active} for e in endpoints],
        "usage": await dev.usage(db, merchant.id),
    }


class KeyIn(CamelModel):
    label: str | None = None
    scopes: list[str] | None = None
    mode: str = "live"


@router.post("/merchants/{merchant_id}/developer/keys", status_code=201)
async def create_key(merchant_id: str, body: KeyIn, user_id=Depends(get_current_user_id),
                     db: AsyncSession = Depends(get_db)) -> dict:
    from app.features import service as features
    from app.models.user import User
    from app.plans import service as plans

    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    await features.require(db, await db.get(User, merchant.user_id), "developer_api")
    await plans.enforce_feature(db, merchant, "api_access")
    key, plain = await dev.issue(db, merchant, label=body.label, scopes=body.scopes, mode=body.mode)
    return {**dev.present_key(key), "key": plain, "note": "Store this key now — it is shown only once."}


@router.post("/merchants/{merchant_id}/developer/keys/{key_id}/rotate", status_code=201)
async def rotate_key(merchant_id: str, key_id: str, user_id=Depends(get_current_user_id),
                     db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    key, plain = await dev.rotate(db, merchant, key_id)
    return {**dev.present_key(key), "key": plain,
            "note": "Store this key now. The old key keeps working for 24 hours, then stops."}


@router.get("/merchants/{merchant_id}/developer/deliveries")
async def my_deliveries(merchant_id: str, status: str | None = Query(default=None, max_length=10),
                        user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    return await dev.deliveries(db, merchant_id=merchant.id, status=status)


@router.post("/merchants/{merchant_id}/developer/deliveries/{delivery_id}/replay", status_code=201)
async def my_replay(merchant_id: str, delivery_id: str, user_id=Depends(get_current_user_id),
                    db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    return dev.present_delivery(await dev.replay(db, delivery_id, merchant_id=merchant.id, by=f"merchant:{user_id}"))


@router.post("/merchants/{merchant_id}/developer/webhooks/{endpoint_id}/test", status_code=201)
async def test_webhook(merchant_id: str, endpoint_id: str, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "developer")
    return dev.present_delivery(await dev.send_test(db, merchant, endpoint_id))


# ─── merchant API (API keys) ────────────────────────────────────────────────


def api_key(scope: str):
    async def _dependency(request: Request, authorization: str | None = Header(default=None),
                          db: AsyncSession = Depends(get_db)) -> Merchant:
        token = (authorization or "").removeprefix("Bearer ").strip()
        merchant, key = await dev.authenticate(db, token)
        request.state.api_merchant_id, request.state.api_key_id, request.state.api_key_prefix = merchant.id, key.id, key.prefix
        dev.require_scope(key, scope)
        return merchant

    return _dependency


LIMIT = [Depends(rate_limit("merchant-api", 120, 60))]


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ApiError(f"{what} not found", status_code=404) from None


@router.get("/merchant-api/orders", dependencies=LIMIT)
async def api_orders(status: str | None = Query(default=None, max_length=10), limit: int = Query(default=50, ge=1, le=200),
                     merchant: Merchant = Depends(api_key("orders:read")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(MarketplaceOrder).where(MarketplaceOrder.merchant_id == merchant.id)
    if status:
        stmt = stmt.where(MarketplaceOrder.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceOrder.created_at.desc()).limit(limit))).scalars().all()
    return [await marketplace.order_dict(db, o, for_customer=False) for o in rows]


@router.get("/merchant-api/orders/{order_id}", dependencies=LIMIT)
async def api_order(order_id: str, merchant: Merchant = Depends(api_key("orders:read")),
                    db: AsyncSession = Depends(get_db)) -> dict:
    o = await db.get(MarketplaceOrder, _uuid(order_id, "Order"))
    if o is None or o.merchant_id != merchant.id:
        raise ApiError("Order not found", status_code=404)
    return await marketplace.order_dict(db, o, for_customer=False)


class FulfilIn(CamelModel):
    delivery: str


@router.post("/merchant-api/orders/{order_id}/fulfil", dependencies=LIMIT)
async def api_fulfil(order_id: str, body: FulfilIn, merchant: Merchant = Depends(api_key("orders:write")),
                     db: AsyncSession = Depends(get_db)) -> dict:
    return await marketplace.order_dict(db, await marketplace.fulfil(db, merchant, order_id, delivery=body.delivery),
                                        for_customer=False)


class RefundIn(CamelModel):
    reason: str
    amount: str | None = None  # empty = everything not yet refunded


@router.post("/merchant-api/orders/{order_id}/refund", dependencies=LIMIT)
async def api_refund(order_id: str, body: RefundIn, merchant: Merchant = Depends(api_key("refunds:write")),
                     db: AsyncSession = Depends(get_db)) -> dict:
    return await marketplace.order_dict(db, await marketplace.refund_order(db, merchant, order_id, reason=body.reason, amount=body.amount or None),
                                        for_customer=False)


@router.get("/merchant-api/subscriptions", dependencies=LIMIT)
async def api_subscriptions(status: str | None = Query(default=None, max_length=10),
                            limit: int = Query(default=50, ge=1, le=200),
                            merchant: Merchant = Depends(api_key("subscriptions:read")),
                            db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(Subscription).where(Subscription.merchant_id == merchant.id)
    if status:
        stmt = stmt.where(Subscription.status == status)
    rows = (await db.execute(stmt.order_by(Subscription.created_at.desc()).limit(limit))).scalars().all()
    return [subscriptions.present(s) for s in rows]


async def _own_sub(db: AsyncSession, merchant: Merchant, sub_id: str) -> Subscription:
    s = await db.get(Subscription, _uuid(sub_id, "Subscription"))
    if s is None or s.merchant_id != merchant.id:
        raise ApiError("Subscription not found", status_code=404)
    return s


@router.get("/merchant-api/subscriptions/{sub_id}", dependencies=LIMIT)
async def api_subscription(sub_id: str, merchant: Merchant = Depends(api_key("subscriptions:read")),
                           db: AsyncSession = Depends(get_db)) -> dict:
    return subscriptions.present(await _own_sub(db, merchant, sub_id))


class CancelIn(CamelModel):
    reason: str
    immediately: bool = False


@router.post("/merchant-api/subscriptions/{sub_id}/cancel", dependencies=LIMIT)
async def api_cancel(sub_id: str, body: CancelIn, merchant: Merchant = Depends(api_key("subscriptions:write")),
                     db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, merchant, sub_id)
    if len((body.reason or "").strip()) < 4:
        raise ApiError("Give a reason; the customer is told")
    await subscriptions.cancel(db, sub, by="merchant", immediately=body.immediately, reason=body.reason)
    await subscriptions._notify(db, sub, "Subscription cancelled by the merchant",
                                f"{merchant.business_name} cancelled your subscription: {body.reason.strip()[:200]}",
                                alert=True)
    return subscriptions.present(sub)


@router.get("/merchant-api/invoices", dependencies=LIMIT)
async def api_invoices(subscription_id: str | None = Query(default=None, alias="subscriptionId"),
                       limit: int = Query(default=50, ge=1, le=200),
                       merchant: Merchant = Depends(api_key("subscriptions:read")),
                       db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(SubscriptionInvoice).where(SubscriptionInvoice.merchant_id == merchant.id)
    if subscription_id:
        stmt = stmt.where(SubscriptionInvoice.subscription_id == _uuid(subscription_id, "Subscription"))
    rows = (await db.execute(stmt.order_by(SubscriptionInvoice.issued_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(i.id), "number": i.number, "subscriptionId": str(i.subscription_id), "status": i.status,
             "currency": i.currency, "amount": str(i.amount), "fee": str(i.fee), "net": str(i.amount - i.fee),
             "periodStart": i.period_start.isoformat(), "periodEnd": i.period_end.isoformat(),
             "paidAt": i.paid_at.isoformat() if i.paid_at else None} for i in rows]


@router.get("/merchant-api/transactions", dependencies=LIMIT)
async def api_transactions(limit: int = Query(default=100, ge=1, le=500),
                           merchant: Merchant = Depends(api_key("reports:read")),
                           db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(MerchantTransaction).where(MerchantTransaction.merchant_id == merchant.id)
                             .order_by(MerchantTransaction.created_at.desc()).limit(limit))).scalars().all()
    return [{"id": str(t.id), "type": str(getattr(t.type, "value", t.type)), "status": str(getattr(t.status, "value", t.status)),
             "amount": str(t.amount), "reference": t.reference, "createdAt": t.created_at.isoformat()} for t in rows]


class SubscriptionSessionIn(CamelModel):
    plan_id: str


@router.post("/merchant-api/subscription-sessions", status_code=201, dependencies=LIMIT)
async def api_subscription_session(body: SubscriptionSessionIn, merchant: Merchant = Depends(api_key("checkout:write")),
                                   db: AsyncSession = Depends(get_db)) -> dict:
    """A link that sends the customer to BukkaPay to review the plan and authorise it themselves. Nothing is
    charged by creating it; you hear about the result through `subscription.created` / `order.paid` webhooks."""
    plan = await db.get(MarketplacePlan, _uuid(body.plan_id, "Plan"))
    product = await db.get(MarketplaceProduct, plan.product_id) if plan else None
    if plan is None or product is None or product.merchant_id != merchant.id:
        raise ApiError("Plan not found", status_code=404)
    if not plan.active or product.status != "published" or plan.interval == "one_time":
        raise ApiError("This plan isn't a live subscription plan", status_code=409)
    url = f"{get_settings().app_url.rstrip('/')}/marketplace-product?id={product.id}&plan={plan.id}"
    return {"url": url, "planId": str(plan.id), "productId": str(product.id), "amount": str(plan.price),
            "currency": plan.currency, "interval": plan.interval, "intervalCount": plan.interval_count}


# ─── admin ──────────────────────────────────────────────────────────────────


@admin_router.get("/developer/deliveries")
async def admin_deliveries(status: str | None = Query(default=None, max_length=10),
                           merchant_id: str | None = Query(default=None, alias="merchantId", max_length=40),
                           _ctx: AdminContext = Depends(require("webhooks.view")),
                           db: AsyncSession = Depends(get_db)) -> list[dict]:
    mid = _uuid(merchant_id, "Merchant") if merchant_id else None
    return await dev.deliveries(db, merchant_id=mid, status=status, limit=200)


@admin_router.post("/developer/deliveries/{delivery_id}/replay", status_code=201)
async def admin_replay(delivery_id: str, ctx: AdminContext = Depends(require("support.manage")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    admin_id = getattr(getattr(ctx, "admin", None), "id", None)
    return dev.present_delivery(await dev.replay(db, delivery_id, by=f"admin:{admin_id}"))


@admin_router.get("/developer/usage")
async def admin_usage(merchant_id: str = Query(alias="merchantId", max_length=40),
                      _ctx: AdminContext = Depends(require("webhooks.view")), db: AsyncSession = Depends(get_db)) -> dict:
    return await dev.usage(db, _uuid(merchant_id, "Merchant"))
