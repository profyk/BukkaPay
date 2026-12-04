"""Admin: marketplace moderation, categories, orders, subscriptions and the ecosystem overview.
Admins can approve/reject/suspend sellers and products, investigate subscriptions and cancel one
(danger code + reason), but can never create or alter a customer's payment authorisation (mandate)."""
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.commerce import marketplace, subscriptions
from app.core.errors import ApiError
from app.db.deps import get_db
from app.models.commerce import (
    MarketplaceCategory,
    MarketplaceOrder,
    MarketplacePlan,
    MarketplaceProduct,
    MarketplaceSeller,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionMandate,
    SubscriptionPaymentAttempt,
)
from app.models.merchant import Merchant
from app.models.user import User
from app.schemas.base import CamelModel

router = APIRouter(tags=["admin-commerce"])


def _admin_id(ctx: AdminContext):
    return getattr(getattr(ctx, "admin", None), "id", None)


class ReviewIn(CamelModel):
    decision: str
    note: str | None = None
    featured: bool | None = None


@router.get("/marketplace/sellers")
async def sellers(status: str | None = Query(default=None, max_length=12),
                  _ctx: AdminContext = Depends(require("merchants.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(MarketplaceSeller, Merchant).join(Merchant, Merchant.id == MarketplaceSeller.merchant_id)
    if status:
        stmt = stmt.where(MarketplaceSeller.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceSeller.updated_at.desc()).limit(500))).all()
    return [{"merchantId": str(s.merchant_id), "status": s.status, "displayName": s.display_name,
             "supportEmail": s.support_email, "website": s.website, "about": s.about, "reviewNote": s.review_note,
             "businessName": m.business_name, "kybStatus": m.kyb_status, "country": m.country_code,
             "appliedAt": s.terms_accepted_at.isoformat(),
             "reviewedAt": s.reviewed_at.isoformat() if s.reviewed_at else None} for s, m in rows]


@router.post("/marketplace/sellers/{merchant_id}/review")
async def review_seller(merchant_id: str, body: ReviewIn, ctx: AdminContext = Depends(require("merchants.manage")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    s = await marketplace.review_seller(db, merchant_id, decision=body.decision, note=body.note, admin_id=_admin_id(ctx))
    return {"merchantId": str(s.merchant_id), "status": s.status, "reviewNote": s.review_note}


@router.get("/marketplace/products")
async def products(status: str | None = Query(default=None, max_length=16),
                   _ctx: AdminContext = Depends(require("merchants.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.api.commerce import _product_admin_dict

    stmt = select(MarketplaceProduct)
    if status:
        stmt = stmt.where(MarketplaceProduct.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceProduct.updated_at.desc()).limit(500))).scalars().all()
    out = []
    for p in rows:
        d = await _product_admin_dict(db, p)
        s = await marketplace.seller(db, p.merchant_id)
        d["sellerName"] = s.display_name if s else None
        d["sellerStatus"] = s.status if s else None
        out.append(d)
    return out


@router.post("/marketplace/products/{product_id}/review")
async def review_product(product_id: str, body: ReviewIn, ctx: AdminContext = Depends(require("merchants.manage")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    p = await marketplace.review_product(db, product_id, decision=body.decision, note=body.note,
                                         admin_id=_admin_id(ctx), featured=body.featured)
    return {"id": str(p.id), "status": p.status, "featured": p.featured, "reviewNote": p.review_note}


class CategoryIn(CamelModel):
    name: str | None = None
    slug: str | None = None
    description: str | None = None
    icon: str | None = None
    sort: int | None = None
    active: bool | None = None


def _cat(c: MarketplaceCategory) -> dict:
    return {"id": str(c.id), "slug": c.slug, "name": c.name, "description": c.description, "icon": c.icon,
            "sort": c.sort, "active": c.active}


@router.get("/marketplace/categories")
async def list_categories(_ctx: AdminContext = Depends(require("merchants.view")),
                          db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(MarketplaceCategory).order_by(MarketplaceCategory.sort, MarketplaceCategory.name))).scalars()
    return [_cat(c) for c in rows]


@router.post("/marketplace/categories", status_code=201)
async def create_category(body: CategoryIn, _ctx: AdminContext = Depends(require("merchants.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    import re

    name = (body.name or "").strip()
    slug = (body.slug or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))[:60]
    if len(name) < 2 or not slug:
        raise ApiError("Give the category a name")
    if (await db.execute(select(MarketplaceCategory.id).where(MarketplaceCategory.slug == slug))).first():
        raise ApiError("A category with this slug exists")
    c = MarketplaceCategory(slug=slug, name=name, description=body.description, icon=body.icon,
                            sort=body.sort or 100, active=body.active is not False)
    db.add(c)
    await db.flush()
    return _cat(c)


@router.patch("/marketplace/categories/{category_id}")
async def update_category(category_id: str, body: CategoryIn, _ctx: AdminContext = Depends(require("merchants.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    c = await db.get(MarketplaceCategory, marketplace._uuid(category_id, "Category"))
    if c is None:
        raise ApiError("Category not found", status_code=404)
    for field in ("name", "description", "icon", "sort", "active"):
        value = getattr(body, field)
        if value is not None:
            setattr(c, field, value)
    await db.flush()
    return _cat(c)


@router.get("/marketplace/orders")
async def orders(status: str | None = Query(default=None, max_length=10), page: int = Query(default=1, ge=1),
                 _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db)) -> dict:
    stmt = select(MarketplaceOrder)
    if status:
        stmt = stmt.where(MarketplaceOrder.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(MarketplaceOrder.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars()
    items = []
    for o in rows:
        d = await marketplace.order_dict(db, o, for_customer=False)
        s = await marketplace.seller(db, o.merchant_id)
        d["sellerName"] = s.display_name if s else None
        d.pop("delivered", None)  # what the buyer received stays between buyer and merchant
        items.append(d)
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // 50))}


@router.get("/subscriptions")
async def list_subscriptions(status: str | None = Query(default=None, max_length=10), page: int = Query(default=1, ge=1),
                             _ctx: AdminContext = Depends(require("transactions.view")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    stmt = select(Subscription)
    if status:
        stmt = stmt.where(Subscription.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(Subscription.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars()
    items = []
    for sub in rows:
        product = await db.get(MarketplaceProduct, sub.product_id)
        plan = await db.get(MarketplacePlan, sub.plan_id)
        merchant = await db.get(Merchant, sub.merchant_id)
        customer = await db.get(User, sub.customer_id)
        d = subscriptions.present(sub, product, plan, merchant.business_name if merchant else None)
        d.update({"customer": {"id": str(sub.customer_id), "name": customer.name if customer else None},
                  "failedAttempts": sub.failed_attempts})
        items.append(d)
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // 50))}


@router.get("/subscriptions/{sub_id}")
async def subscription_detail(sub_id: str, _ctx: AdminContext = Depends(require("transactions.view")),
                              db: AsyncSession = Depends(get_db)) -> dict:
    sub = await db.get(Subscription, marketplace._uuid(sub_id, "Subscription"))
    if sub is None:
        raise ApiError("Subscription not found", status_code=404)
    mandates = (await db.execute(select(SubscriptionMandate).where(
        SubscriptionMandate.customer_id == sub.customer_id, SubscriptionMandate.merchant_id == sub.merchant_id)
        .order_by(SubscriptionMandate.accepted_at.desc()))).scalars().all()
    invoices = (await db.execute(select(SubscriptionInvoice).where(SubscriptionInvoice.subscription_id == sub.id)
                                 .order_by(SubscriptionInvoice.period_start.desc()))).scalars().all()
    attempts = (await db.execute(select(SubscriptionPaymentAttempt).where(
        SubscriptionPaymentAttempt.invoice_id.in_([i.id for i in invoices] or [uuid.uuid4()]))
        .order_by(SubscriptionPaymentAttempt.created_at.desc()))).scalars().all()
    events = (await db.execute(select(SubscriptionEvent).where(SubscriptionEvent.subscription_id == sub.id)
                               .order_by(SubscriptionEvent.created_at.desc()))).scalars().all()
    product = await db.get(MarketplaceProduct, sub.product_id)
    plan = await db.get(MarketplacePlan, sub.plan_id)
    return {
        **subscriptions.present(sub, product, plan),
        "mandates": [{"id": str(m.id), "wording": m.wording, "maxAmount": str(m.max_amount), "currency": m.currency,
                      "acceptedAt": m.accepted_at.isoformat(), "ip": m.ip, "platform": m.platform,
                      "revokedAt": m.revoked_at.isoformat() if m.revoked_at else None, "revokedBy": m.revoked_by,
                      "current": m.id == sub.mandate_id} for m in mandates],
        "invoices": [{"number": i.number, "status": i.status, "amount": str(i.amount), "fee": str(i.fee),
                      "periodStart": i.period_start.isoformat(), "attempts": i.attempts} for i in invoices],
        "attempts": [{"attemptNo": a.attempt_no, "status": a.status, "reason": a.failure_reason,
                      "at": a.created_at.isoformat()} for a in attempts],
        "events": [{"type": e.type, "actor": e.actor, "data": e.data, "at": e.created_at.isoformat()} for e in events],
    }


class AdminCancelIn(CamelModel):
    reason: str


@router.post("/subscriptions/{sub_id}/cancel")
async def admin_cancel(sub_id: str, body: AdminCancelIn, _ctx: AdminContext = Depends(require("merchants.manage")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """E.g. a billing complaint upheld. Stops all future charges; refunds stay with the merchant."""
    sub = await db.get(Subscription, marketplace._uuid(sub_id, "Subscription"))
    if sub is None:
        raise ApiError("Subscription not found", status_code=404)
    if len((body.reason or "").strip()) < 10:
        raise ApiError("Give the reason (at least 10 characters)")
    await subscriptions.cancel(db, sub, by="admin", immediately=True, reason=body.reason)
    await subscriptions._notify(db, sub, "Subscription cancelled by BukkaPay",
                                "BukkaPay support cancelled this subscription; no further payments will be taken.",
                                alert=True)
    return subscriptions.present(sub)


@router.get("/ecosystem/overview")
async def overview(_ctx: AdminContext = Depends(require("dashboard.view")), db: AsyncSession = Depends(get_db)) -> dict:
    """Every figure is counted from records; money is per currency. Gross volume is customers' money paid
    to merchants, BukkaPay revenue is only the fee part, merchant funds are what merchants are owed."""
    since = datetime.now(UTC) - timedelta(days=30)

    async def scalar(stmt):
        return (await db.execute(stmt)).scalar_one()

    paid = (await db.execute(select(MarketplaceOrder.currency, func.count(MarketplaceOrder.id),
                                    func.coalesce(func.sum(MarketplaceOrder.amount), 0),
                                    func.coalesce(func.sum(MarketplaceOrder.fee), 0))
                             .where(MarketplaceOrder.status == "paid").group_by(MarketplaceOrder.currency))).all()
    refunded = dict((await db.execute(select(MarketplaceOrder.currency, func.coalesce(func.sum(MarketplaceOrder.amount), 0))
                                      .where(MarketplaceOrder.status == "refunded")
                                      .group_by(MarketplaceOrder.currency))).all())
    mrr_rows = (await db.execute(select(Subscription.currency, Subscription.interval, Subscription.interval_count,
                                        func.sum(Subscription.amount))
                                 .where(Subscription.status.in_(("active", "past_due")))
                                 .group_by(Subscription.currency, Subscription.interval, Subscription.interval_count))).all()
    mrr: dict = {}
    per_month = {"week": 52 / 12, "month": 1, "year": 1 / 12}
    for ccy, interval, count, total in mrr_rows:
        mrr[ccy] = mrr.get(ccy, 0) + float(total) * per_month[interval] / count
    return {
        "customers": await scalar(select(func.count(User.id)).where(User.account_type == "personal",
                                                                    User.deleted_at.is_(None))),
        "activeCustomers30d": await scalar(select(func.count(func.distinct(MarketplaceOrder.customer_id)))
                                           .where(MarketplaceOrder.created_at >= since)),
        "verifiedMerchants": await scalar(select(func.count(Merchant.id)).where(Merchant.kyb_status == "approved")),
        "marketplaceSellers": await scalar(select(func.count()).select_from(MarketplaceSeller)
                                           .where(MarketplaceSeller.status == "approved")),
        "publishedProducts": await scalar(select(func.count(MarketplaceProduct.id))
                                          .where(MarketplaceProduct.status == "published")),
        "pendingReviews": {
            "sellers": await scalar(select(func.count()).select_from(MarketplaceSeller).where(MarketplaceSeller.status == "pending")),
            "products": await scalar(select(func.count(MarketplaceProduct.id)).where(MarketplaceProduct.status == "pending_review")),
        },
        "subscriptions": {s: await scalar(select(func.count(Subscription.id)).where(Subscription.status == s))
                          for s in ("trialing", "active", "past_due", "cancelled", "expired")},
        "byCurrency": [{
            "currency": ccy, "paidOrders": n, "grossVolume": f"{gross:.2f}", "bukkapayRevenue": f"{fee:.2f}",
            "merchantFunds": f"{gross - fee:.2f}", "refunded": f"{refunded.get(ccy, 0):.2f}",
            "mrr": f"{mrr.get(ccy, 0):.2f}"} for ccy, n, gross, fee in paid],
        "notes": "Gross volume = customers' payments; BukkaPay revenue = fees only; merchant funds = owed to merchants. "
                 "Provider costs and operating expenses are not in these figures, so this is not profit.",
    }


# ─── refund requests (escalated) & reviews ──────────────────────────────────


@router.get("/marketplace/refund-requests")
async def refund_requests(status: str | None = Query(default="escalated", max_length=10),
                          _ctx: AdminContext = Depends(require("support.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.commerce import MarketplaceRefundRequest

    stmt = select(MarketplaceRefundRequest)
    if status:
        stmt = stmt.where(MarketplaceRefundRequest.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceRefundRequest.created_at.desc()).limit(300))).scalars().all()
    out = []
    for r in rows:
        order = await db.get(MarketplaceOrder, r.order_id)
        d = marketplace.refund_request_dict(r, order)
        s = await marketplace.seller(db, r.merchant_id)
        d.update({"sellerName": s.display_name if s else None,
                  "orderAmount": str(order.amount) if order else None,
                  "refundedSoFar": str(order.refunded_amount) if order else None})
        out.append(d)
    return out


class AdminRefundDecision(CamelModel):
    approve: bool
    response: str
    amount: str | None = None


@router.post("/marketplace/refund-requests/{request_id}/decide")
async def decide_refund(request_id: str, body: AdminRefundDecision, ctx: AdminContext = Depends(require("support.manage")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    """An escalated request the merchant didn't answer: BukkaPay decides. Approving moves the merchant's
    money back to the customer (danger code + reason)."""
    from app.models.commerce import MarketplaceRefundRequest

    r = await db.get(MarketplaceRefundRequest, marketplace._uuid(request_id, "Refund request"))
    if r is None:
        raise ApiError("Refund request not found", status_code=404)
    if r.status != "escalated":
        raise ApiError("Only escalated requests are decided by BukkaPay; the merchant decides open ones")
    admin_id = getattr(getattr(ctx, "admin", None), "id", None)
    await marketplace.decide_refund_request(db, r, approve=body.approve, response=body.response,
                                            by=f"admin:{admin_id}", amount=body.amount)
    return marketplace.refund_request_dict(r, await db.get(MarketplaceOrder, r.order_id))


@router.get("/marketplace/reviews")
async def reviews(status: str | None = Query(default=None, max_length=8),
                  _ctx: AdminContext = Depends(require("merchants.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.commerce import MarketplaceReview

    stmt = select(MarketplaceReview, MarketplaceProduct.name, User.name).join(
        MarketplaceProduct, MarketplaceProduct.id == MarketplaceReview.product_id).join(
        User, User.id == MarketplaceReview.customer_id)
    if status:
        stmt = stmt.where(MarketplaceReview.status == status)
    rows = (await db.execute(stmt.order_by(MarketplaceReview.created_at.desc()).limit(300))).all()
    return [{"id": str(r.id), "product": pname, "customer": cname, "rating": r.rating, "comment": r.comment,
             "status": r.status, "createdAt": r.created_at.isoformat()} for r, pname, cname in rows]


class ReviewStatusIn(CamelModel):
    status: str


@router.post("/marketplace/reviews/{review_id}/status")
async def review_status(review_id: str, body: ReviewStatusIn, _ctx: AdminContext = Depends(require("merchants.manage")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    from app.models.commerce import MarketplaceReview

    if body.status not in ("visible", "hidden"):
        raise ApiError("Status is visible or hidden")
    r = await db.get(MarketplaceReview, marketplace._uuid(review_id, "Review"))
    if r is None:
        raise ApiError("Review not found", status_code=404)
    r.status = body.status
    await db.flush()
    return {"id": str(r.id), "status": r.status}
