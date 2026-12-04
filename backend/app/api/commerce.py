"""Marketplace and subscriptions: customer routes (/api/marketplace, /api/subscriptions) and
merchant routes (/api/merchants/{id}/marketplace…, business accounts only, by staff role)."""
from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.commerce import marketplace, subscriptions
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.features import service as features
from app.models.commerce import (
    MarketplaceOrder,
    MarketplacePlan,
    MarketplaceProduct,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
)
from app.models.merchant import Merchant
from app.models.user import User
from app.schemas.base import CamelModel

router = APIRouter(prefix="/api", tags=["commerce"])


async def _customer(db: AsyncSession, user_id, platform: str | None, feature: str = "marketplace") -> User:
    return await features.require_user(db, user_id, feature, platform)


# ─── customer: catalogue ────────────────────────────────────────────────────


@router.get("/marketplace/home")
async def market_home(user_id=Depends(get_current_user_id), x_client_platform: str | None = Header(default=None),
                      db: AsyncSession = Depends(get_db)) -> dict:
    await _customer(db, user_id, x_client_platform)
    return {
        "categories": await marketplace.categories(db),
        "featured": (await marketplace.browse(db, featured=True, limit=10))["items"],
        "popular": (await marketplace.browse(db, sort="popular", limit=10))["items"],
        "newest": (await marketplace.browse(db, sort="newest", limit=10))["items"],
    }


@router.get("/marketplace/products")
async def market_browse(
    q: str | None = Query(default=None, max_length=80), category: str | None = Query(default=None, max_length=60),
    sort: str = Query(default="popular"), page: int = Query(default=1, ge=1), limit: int = Query(default=24, ge=1, le=60),
    user_id=Depends(get_current_user_id), x_client_platform: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _customer(db, user_id, x_client_platform)
    return await marketplace.browse(db, q=q, category=category, sort=sort, page=page, limit=limit)


@router.get("/marketplace/products/{id_or_slug}")
async def market_product(id_or_slug: str, user_id=Depends(get_current_user_id),
                         x_client_platform: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    user = await _customer(db, user_id, x_client_platform)
    out = await marketplace.detail(db, id_or_slug)
    checkout = await features.evaluate(db, user, "marketplace.checkout", x_client_platform)
    out["checkout"] = {"available": checkout.available, "status": checkout.status, "message": checkout.message}
    return out


@router.get("/marketplace/plans/{plan_id}/checkout")
async def checkout_preview(plan_id: str, wallet_id: str | None = Query(default=None, alias="walletId"),
                           user_id=Depends(get_current_user_id), x_client_platform: str | None = Header(default=None),
                           db: AsyncSession = Depends(get_db)) -> dict:
    user = await _customer(db, user_id, x_client_platform)
    return await marketplace.preview(db, user, plan_id, wallet_id)


class CheckoutIn(CamelModel):
    plan_id: str
    wallet_id: str
    pin: str | None = None
    idempotency_key: str
    accept_terms: bool = False
    accept_mandate: bool = False


@router.post("/marketplace/checkout", status_code=201, dependencies=[Depends(rate_limit("payment", 30, 60))])
async def checkout(body: CheckoutIn, request: Request, user_id=Depends(get_current_user_id),
                   x_client_platform: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    return await marketplace.checkout(
        db, user, plan_id=body.plan_id, wallet_id=body.wallet_id, pin=body.pin, idempotency_key=body.idempotency_key,
        accept_terms=body.accept_terms, accept_mandate=body.accept_mandate, platform=x_client_platform,
        ip=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))


@router.get("/marketplace/orders")
async def my_orders(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(MarketplaceOrder).where(MarketplaceOrder.customer_id == user_id)
                             .order_by(MarketplaceOrder.created_at.desc()).limit(100))).scalars().all()
    return [await marketplace.order_dict(db, o, for_customer=True) for o in rows]


@router.get("/marketplace/orders/{order_id}")
async def my_order(order_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    order = await db.get(MarketplaceOrder, marketplace._uuid(order_id, "Order"))
    if order is None or order.customer_id != user_id:
        raise ApiError("Order not found", status_code=404)
    return await marketplace.order_dict(db, order, for_customer=True)


class ReviewIn(CamelModel):
    rating: int
    comment: str | None = None


@router.post("/marketplace/products/{product_id}/reviews", status_code=201)
async def review(product_id: str, body: ReviewIn, user_id=Depends(get_current_user_id),
                 db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    r = await marketplace.add_review(db, user, product_id, rating=body.rating, comment=body.comment)
    return {"id": str(r.id), "rating": r.rating, "comment": r.comment}


# ─── customer: subscriptions ────────────────────────────────────────────────


async def _own_sub(db: AsyncSession, user_id, sub_id: str) -> Subscription:
    sub = await db.get(Subscription, marketplace._uuid(sub_id, "Subscription"))
    if sub is None or sub.customer_id != user_id:
        raise ApiError("Subscription not found", status_code=404)
    return sub


async def _sub_dict(db: AsyncSession, sub: Subscription) -> dict:
    product = await db.get(MarketplaceProduct, sub.product_id)
    plan = await db.get(MarketplacePlan, sub.plan_id)
    merchant = await db.get(Merchant, sub.merchant_id)
    return subscriptions.present(sub, product, plan, merchant.business_name if merchant else None)


@router.get("/subscriptions")
async def my_subscriptions(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(Subscription).where(Subscription.customer_id == user_id)
                             .order_by(Subscription.created_at.desc()))).scalars().all()
    return [await _sub_dict(db, s) for s in rows]


@router.get("/subscriptions/{sub_id}")
async def my_subscription(sub_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, user_id, sub_id)
    invoices = (await db.execute(select(SubscriptionInvoice).where(SubscriptionInvoice.subscription_id == sub.id)
                                 .order_by(SubscriptionInvoice.period_start.desc()))).scalars().all()
    events = (await db.execute(select(SubscriptionEvent).where(SubscriptionEvent.subscription_id == sub.id)
                               .order_by(SubscriptionEvent.created_at.desc()).limit(50))).scalars().all()
    plans = (await db.execute(select(MarketplacePlan).where(MarketplacePlan.product_id == sub.product_id,
                                                            MarketplacePlan.active.is_(True),
                                                            MarketplacePlan.interval != "one_time"))).scalars().all()
    from app.models.commerce import SubscriptionMandate

    mandate = await db.get(SubscriptionMandate, sub.mandate_id)
    return {**await _sub_dict(db, sub),
            "invoices": [{"id": str(i.id), "number": i.number, "status": i.status, "amount": str(i.amount),
                          "currency": i.currency, "periodStart": i.period_start.isoformat(),
                          "periodEnd": i.period_end.isoformat(), "paidAt": i.paid_at.isoformat() if i.paid_at else None,
                          "attempts": i.attempts} for i in invoices],
            "events": [{"type": e.type, "actor": e.actor, "at": e.created_at.isoformat()} for e in events],
            "plans": [marketplace.plan_dict(p) for p in plans],
            "mandate": {"wording": mandate.wording, "acceptedAt": mandate.accepted_at.isoformat(),
                        "revokedAt": mandate.revoked_at.isoformat() if mandate.revoked_at else None} if mandate else None}


@router.post("/subscriptions/{sub_id}/cancel")
async def cancel_subscription(sub_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, user_id, sub_id)
    await subscriptions.cancel(db, sub, by="customer")
    return await _sub_dict(db, sub)


class ChangePlanIn(CamelModel):
    plan_id: str
    accept_mandate: bool = False


@router.post("/subscriptions/{sub_id}/change-plan")
async def change_plan(sub_id: str, body: ChangePlanIn, request: Request, user_id=Depends(get_current_user_id),
                      x_client_platform: str | None = Header(default=None), db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, user_id, sub_id)
    if not body.accept_mandate:
        raise ApiError("Authorise the new amount to change plan")
    plan = await db.get(MarketplacePlan, marketplace._uuid(body.plan_id, "Plan"))
    if plan is None:
        raise ApiError("Plan not found", status_code=404)
    user = await db.get(User, user_id)
    await subscriptions.change_plan(db, sub, plan, customer=user, ip=request.client.host if request.client else None,
                                    user_agent=request.headers.get("user-agent"), platform=x_client_platform)
    return await _sub_dict(db, sub)


@router.post("/subscriptions/{sub_id}/retry", dependencies=[Depends(rate_limit("payment", 30, 60))])
async def retry_subscription(sub_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, user_id, sub_id)
    outcome = await subscriptions.retry_now(db, sub)
    return {"outcome": outcome, "subscription": await _sub_dict(db, sub)}


class WalletIn(CamelModel):
    wallet_id: str


@router.post("/subscriptions/{sub_id}/wallet")
async def subscription_wallet(sub_id: str, body: WalletIn, user_id=Depends(get_current_user_id),
                              db: AsyncSession = Depends(get_db)) -> dict:
    sub = await _own_sub(db, user_id, sub_id)
    user = await db.get(User, user_id)
    await subscriptions.change_wallet(db, sub, user, body.wallet_id)
    return await _sub_dict(db, sub)


# ─── merchant ───────────────────────────────────────────────────────────────


class SellerIn(CamelModel):
    display_name: str
    support_email: str
    about: str | None = None
    website: str | None = None
    logo_url: str | None = None
    accept_terms: bool = False


def _seller(s) -> dict | None:
    if s is None:
        return None
    return {"status": s.status, "displayName": s.display_name, "supportEmail": s.support_email, "about": s.about,
            "website": s.website, "logoUrl": s.logo_url, "reviewNote": s.review_note,
            "reviewedAt": s.reviewed_at.isoformat() if s.reviewed_at else None}


@router.get("/merchants/{merchant_id}/marketplace")
async def merchant_overview(merchant_id: str, user_id=Depends(get_current_user_id),
                            db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "view")
    availability = await features.evaluate(db, await db.get(User, merchant.user_id), "marketplace.selling")
    products = (await db.execute(select(MarketplaceProduct).where(MarketplaceProduct.merchant_id == merchant.id)
                                 .order_by(MarketplaceProduct.created_at.desc()))).scalars().all()
    sales = (await db.execute(select(MarketplaceOrder.currency, func.count(MarketplaceOrder.id),
                                     func.coalesce(func.sum(MarketplaceOrder.amount), 0),
                                     func.coalesce(func.sum(MarketplaceOrder.fee), 0))
                              .where(MarketplaceOrder.merchant_id == merchant.id, MarketplaceOrder.status == "paid")
                              .group_by(MarketplaceOrder.currency))).all()
    active_subs = (await db.execute(select(func.count(Subscription.id)).where(
        Subscription.merchant_id == merchant.id, Subscription.status.in_(("active", "trialing", "past_due"))))).scalar_one()
    return {
        "feature": {"status": availability.status, "message": availability.message},
        "seller": _seller(await marketplace.seller(db, merchant.id)), "role": role,
        "kybStatus": merchant.kyb_status,
        "products": [await _product_admin_dict(db, p) for p in products],
        "sales": [{"currency": c, "orders": n, "gross": f"{g:.2f}", "fees": f"{f:.2f}", "net": f"{g - f:.2f}"}
                  for c, n, g, f in sales],
        "activeSubscriptions": active_subs,
    }


async def _product_admin_dict(db: AsyncSession, p: MarketplaceProduct) -> dict:
    plans = (await db.execute(select(MarketplacePlan).where(MarketplacePlan.product_id == p.id)
                              .order_by(MarketplacePlan.sort, MarketplacePlan.price))).scalars().all()
    return {"id": str(p.id), "slug": p.slug, "name": p.name, "tagline": p.tagline, "description": p.description,
            "logoUrl": p.logo_url, "images": p.images or [], "type": p.product_type, "currency": p.currency,
            "status": p.status, "categoryId": str(p.category_id), "deliveryMethod": p.delivery_method,
            "deliveryDetails": p.delivery_details, "termsUrl": p.terms_url, "refundDays": p.refund_days,
            "refundPolicy": p.refund_policy, "featured": p.featured, "reviewNote": p.review_note,
            "merchantId": str(p.merchant_id),
            "publishedAt": p.published_at.isoformat() if p.published_at else None,
            "plans": [marketplace.plan_dict(pl) for pl in plans]}


@router.post("/merchants/{merchant_id}/marketplace/seller")
async def apply_seller(merchant_id: str, body: SellerIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    await features.require(db, await db.get(User, merchant.user_id), "marketplace.selling")
    s = await marketplace.apply(db, merchant, display_name=body.display_name, support_email=body.support_email,
                                about=body.about, website=body.website, logo_url=body.logo_url,
                                accept_terms=body.accept_terms)
    return _seller(s)


class ProductIn(CamelModel):
    name: str | None = None
    tagline: str | None = None
    description: str | None = None
    category_id: str | None = None
    product_type: str | None = None
    currency: str | None = None
    logo_url: str | None = None
    images: list[str] | None = None
    delivery_method: str | None = None
    delivery_details: str | None = None
    terms_url: str | None = None
    refund_days: int | None = None
    refund_policy: str | None = None


@router.post("/merchants/{merchant_id}/marketplace/products", status_code=201)
async def create_product(merchant_id: str, body: ProductIn, user_id=Depends(get_current_user_id),
                         db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    await features.require(db, await db.get(User, merchant.user_id), "marketplace.selling")
    p = await marketplace.create_product(db, merchant, body.model_dump(exclude_unset=True))
    return await _product_admin_dict(db, p)


@router.patch("/merchants/{merchant_id}/marketplace/products/{product_id}")
async def update_product(merchant_id: str, product_id: str, body: ProductIn, user_id=Depends(get_current_user_id),
                         db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    p = await marketplace.update_product(db, merchant, product_id, body.model_dump(exclude_unset=True))
    return await _product_admin_dict(db, p)


class PlanIn(CamelModel):
    name: str
    price: str
    description: str | None = None
    interval: str | None = None
    interval_count: int | None = None
    trial_days: int | None = None
    features: list[str] | None = None
    sort: int | None = None


@router.post("/merchants/{merchant_id}/marketplace/products/{product_id}/plans", status_code=201)
async def add_plan(merchant_id: str, product_id: str, body: PlanIn, user_id=Depends(get_current_user_id),
                   db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    plan = await marketplace.add_plan(db, merchant, product_id, body.model_dump(exclude_unset=True))
    return marketplace.plan_dict(plan)


@router.post("/merchants/{merchant_id}/marketplace/plans/{plan_id}/deactivate")
async def deactivate_plan(merchant_id: str, plan_id: str, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    return marketplace.plan_dict(await marketplace.deactivate_plan(db, merchant, plan_id))


@router.post("/merchants/{merchant_id}/marketplace/products/{product_id}/submit")
async def submit_product(merchant_id: str, product_id: str, user_id=Depends(get_current_user_id),
                         db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    return await _product_admin_dict(db, await marketplace.submit(db, merchant, product_id))


@router.post("/merchants/{merchant_id}/marketplace/products/{product_id}/archive")
async def archive_product(merchant_id: str, product_id: str, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    return await _product_admin_dict(db, await marketplace.archive(db, merchant, product_id))


@router.get("/merchants/{merchant_id}/marketplace/orders")
async def merchant_orders(merchant_id: str, status: str | None = Query(default=None, max_length=10),
                          page: int = Query(default=1, ge=1), user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "view")
    stmt = select(MarketplaceOrder).where(MarketplaceOrder.merchant_id == merchant.id)
    if status:
        stmt = stmt.where(MarketplaceOrder.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(MarketplaceOrder.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars()
    return {"items": [await marketplace.order_dict(db, o, for_customer=False) for o in rows], "total": total,
            "page": page, "pages": max(1, -(-total // 50))}


class FulfilIn(CamelModel):
    delivery: str


@router.post("/merchants/{merchant_id}/marketplace/orders/{order_id}/fulfil")
async def fulfil_order(merchant_id: str, order_id: str, body: FulfilIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "collect")
    return await marketplace.order_dict(db, await marketplace.fulfil(db, merchant, order_id, delivery=body.delivery),
                                        for_customer=False)


class RefundIn(CamelModel):
    reason: str
    pin: str | None = None
    amount: str | None = None  # empty = everything not yet refunded


@router.post("/merchants/{merchant_id}/marketplace/orders/{order_id}/refund")
async def refund_order(merchant_id: str, order_id: str, body: RefundIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import pin_service

    merchant, _ = await merchant_access(db, merchant_id, user_id, "refund")
    await pin_service.verify_pin(db, user_id, body.pin)
    order = await marketplace.refund_order(db, merchant, order_id, reason=body.reason, amount=body.amount or None)
    return await marketplace.order_dict(db, order, for_customer=False)


@router.get("/merchants/{merchant_id}/marketplace/subscribers")
async def merchant_subscribers(merchant_id: str, status: str | None = Query(default=None, max_length=10),
                               user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "view")
    stmt = select(Subscription, User).join(User, User.id == Subscription.customer_id).where(
        Subscription.merchant_id == merchant.id)
    if status:
        stmt = stmt.where(Subscription.status == status)
    rows = (await db.execute(stmt.order_by(Subscription.created_at.desc()).limit(500))).all()
    out = []
    for sub, customer in rows:
        d = await _sub_dict(db, sub)
        d["customer"] = {"id": str(customer.id), "name": customer.name, "email": customer.email}
        d["failedAttempts"] = sub.failed_attempts
        out.append(d)
    return out


class MerchantCancelIn(CamelModel):
    reason: str
    immediately: bool = False


@router.post("/merchants/{merchant_id}/marketplace/subscriptions/{sub_id}/cancel")
async def merchant_cancel(merchant_id: str, sub_id: str, body: MerchantCancelIn, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "refund")
    sub = await db.get(Subscription, marketplace._uuid(sub_id, "Subscription"))
    if sub is None or sub.merchant_id != merchant.id:
        raise ApiError("Subscription not found", status_code=404)
    if len((body.reason or "").strip()) < 4:
        raise ApiError("Give a reason; the customer is told")
    await subscriptions.cancel(db, sub, by="merchant", immediately=body.immediately, reason=body.reason)
    await subscriptions._notify(db, sub, "Subscription cancelled by the merchant",
                                f"{merchant.business_name} cancelled your subscription: {body.reason.strip()[:200]}",
                                alert=True)
    return await _sub_dict(db, sub)


@router.get("/marketplace/categories")
async def categories(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await marketplace.categories(db)


@router.get("/merchants/{merchant_id}/marketplace/categories")
async def merchant_categories(merchant_id: str, user_id=Depends(get_current_user_id),
                              db: AsyncSession = Depends(get_db)) -> list[dict]:
    await merchant_access(db, merchant_id, user_id, "view")
    return await marketplace.categories(db)


# ─── refund requests ────────────────────────────────────────────────────────


class RefundRequestIn(CamelModel):
    reason: str
    amount: str | None = None


@router.post("/marketplace/orders/{order_id}/refund-request", status_code=201)
async def request_refund(order_id: str, body: RefundRequestIn, user_id=Depends(get_current_user_id),
                         db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    r = await marketplace.request_refund(db, user, order_id, reason=body.reason, amount=body.amount)
    return marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id))


@router.get("/marketplace/refund-requests")
async def my_refund_requests(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.commerce import MarketplaceRefundRequest

    rows = (await db.execute(select(MarketplaceRefundRequest).where(MarketplaceRefundRequest.customer_id == user_id)
                             .order_by(MarketplaceRefundRequest.created_at.desc()))).scalars().all()
    return [marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id)) for r in rows]


@router.post("/marketplace/refund-requests/{request_id}/cancel")
async def cancel_refund_request(request_id: str, user_id=Depends(get_current_user_id),
                                db: AsyncSession = Depends(get_db)) -> dict:
    from app.models.commerce import MarketplaceRefundRequest

    r = await db.get(MarketplaceRefundRequest, marketplace._uuid(request_id, "Refund request"))
    if r is None or r.customer_id != user_id:
        raise ApiError("Refund request not found", status_code=404)
    if r.status not in ("open", "escalated"):
        raise ApiError(f"This request is {r.status}")
    r.status = "cancelled"
    await db.flush()
    return marketplace.refund_request_dict(r)


@router.get("/merchants/{merchant_id}/marketplace/refund-requests")
async def merchant_refund_requests(merchant_id: str, status: str | None = Query(default=None, max_length=10),
                                   user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.commerce import MarketplaceRefundRequest

    merchant, _ = await merchant_access(db, merchant_id, user_id, "view")
    stmt = select(MarketplaceRefundRequest).where(MarketplaceRefundRequest.merchant_id == merchant.id)
    if status:
        stmt = stmt.where(MarketplaceRefundRequest.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceRefundRequest.created_at.desc()).limit(300))).scalars().all()
    return [marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id)) for r in rows]


class DecideIn(CamelModel):
    response: str | None = None
    amount: str | None = None
    pin: str | None = None


@router.post("/merchants/{merchant_id}/marketplace/refund-requests/{request_id}/approve")
async def approve_refund_request(merchant_id: str, request_id: str, body: DecideIn, user_id=Depends(get_current_user_id),
                                 db: AsyncSession = Depends(get_db)) -> dict:
    from app.services import pin_service

    merchant, _ = await merchant_access(db, merchant_id, user_id, "refund")
    await pin_service.verify_pin(db, user_id, body.pin)
    r = await marketplace.own_refund_request(db, merchant, request_id)
    await marketplace.decide_refund_request(db, r, approve=True, response=body.response, by=f"merchant:{user_id}",
                                            amount=body.amount, merchant=merchant)
    return marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id))


@router.post("/merchants/{merchant_id}/marketplace/refund-requests/{request_id}/decline")
async def decline_refund_request(merchant_id: str, request_id: str, body: DecideIn, user_id=Depends(get_current_user_id),
                                 db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "refund")
    r = await marketplace.own_refund_request(db, merchant, request_id)
    await marketplace.decide_refund_request(db, r, approve=False, response=body.response, by=f"merchant:{user_id}",
                                            merchant=merchant)
    return marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id))
