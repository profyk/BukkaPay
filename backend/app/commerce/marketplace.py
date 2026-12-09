"""Digital marketplace: sellers, products, plans, checkout, delivery, refunds, reviews.

Who decides what:
- A merchant applies to sell; an ADMIN approves (only merchants whose business verification is
  approved). Nothing is approved automatically.
- A merchant drafts products and plans and submits them; an ADMIN publishes, rejects or suspends.
  Editing a published product's content sends it back to review.
- A customer buys with their PIN, from their own wallet in the price's currency, only when the
  marketplace and checkout features are available to them on this platform (server-side).
- Products are delivered only after the ledger entry exists: automatically for access links,
  downloads and licence keys (the merchant's stored details), otherwise by the merchant
  (dashboard or API) — never from a client "success" message.
"""
from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce import payments
from app.core.errors import ApiError
from app.ledger import posting
from app.models.commerce import (
    DELIVERY_METHODS,
    MarketplaceCategory,
    MarketplaceOrder,
    MarketplacePlan,
    MarketplaceProduct,
    MarketplaceReview,
    MarketplaceSeller,
)
from app.models.merchant import Merchant
from app.models.user import User

AUTO_DELIVERY = ("access_link", "download", "license_key")
CONTENT_FIELDS = ("name", "tagline", "description", "logo_url", "images", "category_id", "delivery_method",
                  "delivery_details", "terms_url", "refund_days", "refund_policy")


def _now() -> datetime:
    return datetime.now(UTC)


def _uuid(value, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ApiError(f"{what} not found", status_code=404) from None


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "product"
    return f"{s}-{uuid.uuid4().hex[:6]}"


def _url(value: str | None, what: str) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if not re.match(r"^https://[^\s]+$", v) or len(v) > 1000:
        raise ApiError(f"{what} must be an https:// link")
    return v


# ─── sellers ────────────────────────────────────────────────────────────────


async def seller(db: AsyncSession, merchant_id) -> MarketplaceSeller | None:
    return await db.get(MarketplaceSeller, merchant_id)


async def apply(db: AsyncSession, merchant: Merchant, *, display_name: str, support_email: str, about: str | None,
                website: str | None, logo_url: str | None, accept_terms: bool) -> MarketplaceSeller:
    if not accept_terms:
        raise ApiError("Accept the marketplace seller terms to apply")
    name = (display_name or "").strip()
    email = (support_email or "").strip().lower()
    if len(name) < 2 or not re.match(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$", email):
        raise ApiError("Give a store name and a support email customers can write to")
    s = await seller(db, merchant.id)
    if s is not None and s.status in ("approved", "suspended"):
        raise ApiError(f"Your seller account is {s.status}")
    if s is None:
        s = MarketplaceSeller(merchant_id=merchant.id, terms_accepted_at=_now(), display_name=name, support_email=email)
        db.add(s)
    s.status, s.display_name, s.support_email = "pending", name, email
    s.about, s.website, s.logo_url = (about or "").strip()[:2000] or None, _url(website, "Website"), _url(logo_url, "Logo")
    s.terms_accepted_at, s.review_note = _now(), None
    await db.flush()
    return s


async def review_seller(db: AsyncSession, merchant_id, *, decision: str, note: str | None, admin_id) -> MarketplaceSeller:
    s = await seller(db, _uuid(merchant_id, "Seller"))
    if s is None:
        raise ApiError("Seller not found", status_code=404)
    merchant = await db.get(Merchant, s.merchant_id)
    target = {"approve": "approved", "reject": "rejected", "suspend": "suspended"}.get(decision)
    if target is None:
        raise ApiError("Decision must be approve, reject or suspend")
    if target == "approved" and (merchant is None or merchant.kyb_status != "approved"):
        raise ApiError("Approve the business verification (KYB) first", status_code=409)
    if target in ("rejected", "suspended") and not (note or "").strip():
        raise ApiError("Say why, so the merchant knows what to fix")
    s.status, s.review_note, s.reviewed_by, s.reviewed_at = target, (note or "").strip()[:1000] or None, admin_id, _now()
    if target == "suspended":
        # Their products leave the store at once; existing subscriptions keep their terms.
        products = (await db.execute(select(MarketplaceProduct).where(
            MarketplaceProduct.merchant_id == s.merchant_id, MarketplaceProduct.status == "published"))).scalars()
        for p in products:
            p.status = "suspended"
    await db.flush()
    return s


async def require_approved_seller(db: AsyncSession, merchant: Merchant) -> MarketplaceSeller:
    s = await seller(db, merchant.id)
    if s is None or s.status != "approved":
        raise ApiError("Your marketplace seller application must be approved first", status_code=403)
    return s


# ─── products & plans (merchant) ────────────────────────────────────────────


async def _category(db: AsyncSession, category_id) -> MarketplaceCategory:
    c = await db.get(MarketplaceCategory, _uuid(category_id, "Category"))
    if c is None or not c.active:
        raise ApiError("Choose an active category")
    return c


def _apply_content(p: MarketplaceProduct, data: dict) -> None:
    if "name" in data:
        name = (data["name"] or "").strip()
        if not 2 <= len(name) <= 120:
            raise ApiError("Product name must be 2–120 characters")
        p.name = name
    if "tagline" in data:
        p.tagline = (data["tagline"] or "").strip()[:160] or None
    if "description" in data:
        d = (data["description"] or "").strip()
        if len(d) < 20:
            raise ApiError("Describe the product (at least 20 characters)")
        p.description = d[:10000]
    if "logo_url" in data:
        p.logo_url = _url(data["logo_url"], "Logo")
    if "images" in data:
        imgs = [_url(u, "Image") for u in (data["images"] or [])][:8]
        p.images = [u for u in imgs if u]
    if "delivery_method" in data:
        if data["delivery_method"] not in DELIVERY_METHODS:
            raise ApiError("Delivery is one of: access link, download, licence key, merchant API, manual")
        p.delivery_method = data["delivery_method"]
    if "delivery_details" in data:
        p.delivery_details = (data["delivery_details"] or "").strip()[:4000] or None
    if "terms_url" in data:
        p.terms_url = _url(data["terms_url"], "Terms link")
    if "refund_days" in data and data["refund_days"] is not None:
        days = int(data["refund_days"])
        if not 0 <= days <= 365:
            raise ApiError("Refund window is 0–365 days")
        p.refund_days = days
    if "refund_policy" in data:
        rp = (data["refund_policy"] or "").strip()
        if len(rp) < 10:
            raise ApiError("State your refund policy")
        p.refund_policy = rp[:4000]


async def create_product(db: AsyncSession, merchant: Merchant, data: dict) -> MarketplaceProduct:
    await require_approved_seller(db, merchant)
    from app.reference import currencies

    currency = (data.get("currency") or "").upper()
    await currencies.require_wallet_currency(db, currency)
    if data.get("product_type") not in ("one_time", "subscription"):
        raise ApiError("Product type is one_time or subscription")
    await _category(db, data.get("category_id"))
    p = MarketplaceProduct(merchant_id=merchant.id, category_id=_uuid(data["category_id"], "Category"),
                           slug=_slugify(data.get("name") or "product"), product_type=data["product_type"],
                           currency=currency, status="draft", images=[], refund_days=0, featured=False,
                           delivery_method="manual", description="", refund_policy="", name="")
    _apply_content(p, {k: data.get(k) for k in CONTENT_FIELDS if k in data})
    if not p.name or not p.description or not p.refund_policy:
        raise ApiError("Name, description and refund policy are required")
    db.add(p)
    await db.flush()
    return p


async def own_product(db: AsyncSession, merchant: Merchant, product_id) -> MarketplaceProduct:
    p = await db.get(MarketplaceProduct, _uuid(product_id, "Product"))
    if p is None or p.merchant_id != merchant.id:
        raise ApiError("Product not found", status_code=404)
    return p


async def update_product(db: AsyncSession, merchant: Merchant, product_id, data: dict) -> MarketplaceProduct:
    p = await own_product(db, merchant, product_id)
    if p.status in ("archived", "suspended"):
        raise ApiError(f"This product is {p.status} and can't be edited")
    if "category_id" in data and data["category_id"]:
        await _category(db, data["category_id"])
        p.category_id = _uuid(data["category_id"], "Category")
    _apply_content(p, {k: v for k, v in data.items() if k in CONTENT_FIELDS and k != "category_id"})
    if p.status == "published":
        p.status = "pending_review"  # changed content is reviewed again before customers see it
    await db.flush()
    return p


async def add_plan(db: AsyncSession, merchant: Merchant, product_id, data: dict) -> MarketplacePlan:
    p = await own_product(db, merchant, product_id)
    price = posting.parse_amount(data.get("price"), field="price")
    interval = data.get("interval") or ("one_time" if p.product_type == "one_time" else "month")
    if p.product_type == "one_time" and interval != "one_time":
        raise ApiError("One-time products have one-time prices")
    if p.product_type == "subscription" and interval not in ("week", "month", "year"):
        raise ApiError("Subscriptions renew every week, month or year")
    count = int(data.get("interval_count") or 1)
    trial = int(data.get("trial_days") or 0)
    if not 1 <= count <= 12 or not 0 <= trial <= 90:
        raise ApiError("Billing every 1–12 periods; free trial 0–90 days")
    name = (data.get("name") or "").strip()
    if not 1 <= len(name) <= 60:
        raise ApiError("Give the plan a name")
    plan = MarketplacePlan(product_id=p.id, name=name, description=(data.get("description") or "").strip()[:500] or None,
                           price=price, currency=p.currency, interval=interval, interval_count=count,
                           trial_days=trial if interval != "one_time" else 0,
                           features=[str(f)[:120] for f in (data.get("features") or [])][:12],
                           sort=int(data.get("sort") or 100), active=True)
    db.add(plan)
    await db.flush()
    return plan


async def deactivate_plan(db: AsyncSession, merchant: Merchant, plan_id) -> MarketplacePlan:
    """Prices never change in place (subscribers' mandates name the amount): retire a plan, add a new one."""
    plan = await db.get(MarketplacePlan, _uuid(plan_id, "Plan"))
    product = await db.get(MarketplaceProduct, plan.product_id) if plan else None
    if plan is None or product is None or product.merchant_id != merchant.id:
        raise ApiError("Plan not found", status_code=404)
    plan.active = False
    await db.flush()
    return plan


async def submit(db: AsyncSession, merchant: Merchant, product_id) -> MarketplaceProduct:
    await require_approved_seller(db, merchant)
    p = await own_product(db, merchant, product_id)
    if p.status not in ("draft", "rejected", "pending_review"):
        raise ApiError(f"This product is {p.status}")
    plans = (await db.execute(select(func.count(MarketplacePlan.id)).where(
        MarketplacePlan.product_id == p.id, MarketplacePlan.active.is_(True)))).scalar_one()
    if not plans:
        raise ApiError("Add at least one price before submitting")
    if p.delivery_method in AUTO_DELIVERY and not p.delivery_details:
        raise ApiError("Add the delivery details buyers receive (link, download or licence instructions)")
    p.status, p.review_note = "pending_review", None
    await db.flush()
    return p


async def archive(db: AsyncSession, merchant: Merchant, product_id) -> MarketplaceProduct:
    p = await own_product(db, merchant, product_id)
    p.status = "archived"
    await db.flush()
    return p


async def review_product(db: AsyncSession, product_id, *, decision: str, note: str | None, admin_id,
                         featured: bool | None = None) -> MarketplaceProduct:
    p = await db.get(MarketplaceProduct, _uuid(product_id, "Product"))
    if p is None:
        raise ApiError("Product not found", status_code=404)
    if decision == "feature":
        if p.status != "published":
            raise ApiError("Only published products can be featured")
        p.featured = bool(featured)
        await db.flush()
        return p
    target = {"approve": "published", "reject": "rejected", "suspend": "suspended"}.get(decision)
    if target is None:
        raise ApiError("Decision must be approve, reject, suspend or feature")
    if target == "published":
        if p.status != "pending_review":
            raise ApiError("Only products waiting for review can be published")
        s = await seller(db, p.merchant_id)
        if s is None or s.status != "approved":
            raise ApiError("The seller isn't approved", status_code=409)
        p.published_at = p.published_at or _now()
    elif not (note or "").strip():
        raise ApiError("Say why, so the merchant knows what to fix")
    if target != "published":
        p.featured = False
    p.status, p.review_note, p.reviewed_by, p.reviewed_at = target, (note or "").strip()[:1000] or None, admin_id, _now()
    await db.flush()
    return p


# ─── catalogue (customers) ──────────────────────────────────────────────────


def _visible():
    return (MarketplaceProduct.status == "published",
            MarketplaceSeller.status == "approved")


async def _ratings(db: AsyncSession, product_ids: list) -> dict:
    if not product_ids:
        return {}
    rows = await db.execute(select(MarketplaceReview.product_id, func.avg(MarketplaceReview.rating),
                                   func.count(MarketplaceReview.id))
                            .where(MarketplaceReview.product_id.in_(product_ids), MarketplaceReview.status == "visible")
                            .group_by(MarketplaceReview.product_id))
    return {pid: (round(float(avg), 1), n) for pid, avg, n in rows.all()}


async def _from_prices(db: AsyncSession, product_ids: list) -> dict:
    if not product_ids:
        return {}
    rows = await db.execute(select(MarketplacePlan).where(MarketplacePlan.product_id.in_(product_ids),
                                                          MarketplacePlan.active.is_(True)))
    out: dict = {}
    for plan in rows.scalars():
        cur = out.get(plan.product_id)
        if cur is None or plan.price < cur.price:
            out[plan.product_id] = plan
    return out


def card(p: MarketplaceProduct, s: MarketplaceSeller, c: MarketplaceCategory | None, from_plan, rating) -> dict:
    return {
        "id": str(p.id), "slug": p.slug, "name": p.name, "tagline": p.tagline, "logoUrl": p.logo_url,
        "type": p.product_type, "currency": p.currency, "featured": p.featured,
        "category": {"slug": c.slug, "name": c.name} if c else None,
        "seller": {"id": str(s.merchant_id), "name": s.display_name},
        "fromPrice": str(from_plan.price) if from_plan else None,
        "fromInterval": from_plan.interval if from_plan else None,
        "rating": rating[0] if rating else None, "reviews": rating[1] if rating else 0,
    }


async def browse(db: AsyncSession, *, q: str | None = None, category: str | None = None, sort: str = "popular",
                 featured: bool | None = None, page: int = 1, limit: int = 24) -> dict:
    stmt = (select(MarketplaceProduct, MarketplaceSeller, MarketplaceCategory)
            .join(MarketplaceSeller, MarketplaceSeller.merchant_id == MarketplaceProduct.merchant_id)
            .join(MarketplaceCategory, MarketplaceCategory.id == MarketplaceProduct.category_id)
            .where(*_visible()))
    if category:
        stmt = stmt.where(MarketplaceCategory.slug == category)
    if featured:
        stmt = stmt.where(MarketplaceProduct.featured.is_(True))
    if q and q.strip():
        needle = f"%{q.strip()[:80]}%"
        stmt = stmt.where(or_(MarketplaceProduct.name.ilike(needle), MarketplaceProduct.tagline.ilike(needle),
                              MarketplaceProduct.description.ilike(needle), MarketplaceSeller.display_name.ilike(needle)))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    if sort == "newest":
        stmt = stmt.order_by(MarketplaceProduct.published_at.desc())
    elif sort == "name":
        stmt = stmt.order_by(MarketplaceProduct.name)
    else:  # popular: most paid orders, then newest
        sales = (select(MarketplaceOrder.product_id, func.count(MarketplaceOrder.id).label("n"))
                 .where(MarketplaceOrder.status == "paid").group_by(MarketplaceOrder.product_id).subquery())
        stmt = stmt.outerjoin(sales, sales.c.product_id == MarketplaceProduct.id).order_by(
            func.coalesce(sales.c.n, 0).desc(), MarketplaceProduct.published_at.desc())
    rows = (await db.execute(stmt.offset((page - 1) * limit).limit(limit))).all()
    ids = [p.id for p, _, _ in rows]
    prices, ratings = await _from_prices(db, ids), await _ratings(db, ids)
    return {"items": [card(p, s, c, prices.get(p.id), ratings.get(p.id)) for p, s, c in rows],
            "total": total, "page": page, "pages": max(1, -(-total // limit))}


async def categories(db: AsyncSession) -> list[dict]:
    counts = dict((await db.execute(
        select(MarketplaceProduct.category_id, func.count(MarketplaceProduct.id))
        .join(MarketplaceSeller, MarketplaceSeller.merchant_id == MarketplaceProduct.merchant_id)
        .where(*_visible()).group_by(MarketplaceProduct.category_id))).all())
    rows = (await db.execute(select(MarketplaceCategory).where(MarketplaceCategory.active.is_(True))
                             .order_by(MarketplaceCategory.sort, MarketplaceCategory.name))).scalars().all()
    return [{"id": str(c.id), "slug": c.slug, "name": c.name, "description": c.description, "icon": c.icon,
             "products": counts.get(c.id, 0)} for c in rows]


def plan_dict(plan: MarketplacePlan) -> dict:
    from app.commerce.subscriptions import every

    return {"id": str(plan.id), "name": plan.name, "description": plan.description, "price": str(plan.price),
            "currency": plan.currency, "interval": plan.interval, "intervalCount": plan.interval_count,
            "every": every(plan) if plan.interval != "one_time" else None, "trialDays": plan.trial_days,
            "features": plan.features or [], "active": plan.active}


async def detail(db: AsyncSession, id_or_slug: str) -> dict:
    stmt = (select(MarketplaceProduct, MarketplaceSeller, MarketplaceCategory)
            .join(MarketplaceSeller, MarketplaceSeller.merchant_id == MarketplaceProduct.merchant_id)
            .join(MarketplaceCategory, MarketplaceCategory.id == MarketplaceProduct.category_id)
            .where(*_visible()))
    try:
        stmt = stmt.where(MarketplaceProduct.id == uuid.UUID(id_or_slug))
    except ValueError:
        stmt = stmt.where(MarketplaceProduct.slug == id_or_slug)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise ApiError("Product not found", status_code=404)
    p, s, c = row
    plans = (await db.execute(select(MarketplacePlan).where(MarketplacePlan.product_id == p.id,
                                                            MarketplacePlan.active.is_(True))
                              .order_by(MarketplacePlan.sort, MarketplacePlan.price))).scalars().all()
    rating = (await _ratings(db, [p.id])).get(p.id)
    reviews = (await db.execute(select(MarketplaceReview, User.name).join(User, User.id == MarketplaceReview.customer_id)
                                .where(MarketplaceReview.product_id == p.id, MarketplaceReview.status == "visible")
                                .order_by(MarketplaceReview.created_at.desc()).limit(20))).all()
    return {
        **card(p, s, c, min(plans, key=lambda x: x.price) if plans else None, rating),
        "description": p.description, "images": p.images or [], "deliveryMethod": p.delivery_method,
        "termsUrl": p.terms_url, "refundDays": p.refund_days, "refundPolicy": p.refund_policy,
        "plans": [plan_dict(pl) for pl in plans],
        "seller": {"id": str(s.merchant_id), "name": s.display_name, "about": s.about, "website": s.website,
                   "supportEmail": s.support_email, "logoUrl": s.logo_url},
        "reviewList": [{"rating": r.rating, "comment": r.comment, "by": (name or "Customer").split(" ")[0],
                        "at": r.created_at.isoformat()} for r, name in reviews],
    }


# ─── checkout ───────────────────────────────────────────────────────────────


async def _buyable(db: AsyncSession, plan_id) -> tuple[MarketplacePlan, MarketplaceProduct, Merchant]:
    plan = await db.get(MarketplacePlan, _uuid(plan_id, "Plan"))
    product = await db.get(MarketplaceProduct, plan.product_id) if plan else None
    if plan is None or product is None or not plan.active or product.status != "published":
        raise ApiError("This product isn't available", status_code=404)
    s = await seller(db, product.merchant_id)
    merchant = await db.get(Merchant, product.merchant_id)
    if s is None or s.status != "approved" or merchant is None:
        raise ApiError("This product isn't available", status_code=404)
    return plan, product, merchant


async def preview(db: AsyncSession, user: User, plan_id, wallet_id=None) -> dict:
    """Everything the checkout must show before the customer confirms."""
    from app.commerce.subscriptions import every, mandate_wording
    from app.models.commerce import Subscription
    from app.models.wallet import WalletCard

    plan, product, merchant = await _buyable(db, plan_id)
    s = await seller(db, merchant.id)
    wallets = (await db.execute(select(WalletCard).where(WalletCard.user_id == user.id,
                                                         WalletCard.currency == plan.currency))).scalars().all()
    wallet = next((w for w in wallets if str(w.id) == str(wallet_id)), wallets[0] if wallets else None)
    recurring = plan.interval != "one_time"
    had_before = recurring and (await db.execute(select(Subscription.id).where(
        Subscription.customer_id == user.id, Subscription.product_id == product.id))).first() is not None
    trial = 0 if had_before else plan.trial_days
    return {
        "plan": plan_dict(plan), "product": {"id": str(product.id), "name": product.name, "logoUrl": product.logo_url},
        "merchant": {"name": s.display_name, "supportEmail": s.support_email, "website": s.website,
                     "legalName": merchant.business_name},
        "currency": plan.currency, "price": str(plan.price),
        "fees": "0.00",  # BukkaPay's fee is paid by the merchant out of the sale
        "taxes": "Included in the price set by the merchant",
        "totalToday": "0.00" if trial else str(plan.price),
        "recurring": recurring, "every": every(plan) if recurring else None, "trialDays": trial,
        "refundPolicy": product.refund_policy, "refundDays": product.refund_days, "termsUrl": product.terms_url,
        "wallets": [{"id": str(w.id), "currency": w.currency, "balance": str(w.balance), "type": w.wallet_type}
                    for w in wallets],
        "mandate": mandate_wording(merchant_name=merchant.business_name, product_name=product.name, plan=plan,
                                   wallet=wallet, trial_days=trial) if (recurring and wallet) else None,
        "canPay": bool(wallet),
        "reason": None if wallet else f"You need a {plan.currency} wallet to buy this.",
    }


async def checkout(db: AsyncSession, user: User, *, plan_id, wallet_id, pin: str | None, idempotency_key: str,
                   accept_terms: bool, accept_mandate: bool, platform: str | None, ip: str | None,
                   user_agent: str | None) -> dict:
    from app.commerce import subscriptions
    from app.features import service as features
    from app.services import pin_service

    await features.require(db, user, "marketplace", platform)
    await features.require(db, user, "marketplace.checkout", platform)
    key = (idempotency_key or "").strip()
    if not 8 <= len(key) <= 80:
        raise ApiError("Missing idempotency key")
    existing = (await db.execute(select(MarketplaceOrder).where(
        MarketplaceOrder.customer_id == user.id, MarketplaceOrder.idempotency_key == key))).scalar_one_or_none()
    if existing is not None:  # a retried tap: the same answer, never a second charge
        if str(existing.plan_id) != str(plan_id):
            raise ApiError("This checkout was already used for another product", status_code=409)
        return {"order": await order_dict(db, existing, for_customer=True), "subscription": None, "replayed": True}
    if not accept_terms:
        raise ApiError("Accept the product's terms and refund policy to continue")
    await pin_service.verify_pin(db, user.id, pin)
    plan, product, merchant = await _buyable(db, plan_id)
    wallet = await payments.own_wallet(db, user, wallet_id, plan.currency)

    if plan.interval != "one_time":
        await features.require(db, user, "subscriptions", platform)
        if not accept_mandate:
            raise ApiError("Authorise the recurring payment to subscribe")
        sub, order = await subscriptions.start(db, customer=user, merchant=merchant, product=product, plan=plan,
                                               wallet=wallet, idempotency_key=key, platform=platform, ip=ip,
                                               user_agent=user_agent)
        return {"order": await order_dict(db, order, for_customer=True) if order else None,
                "subscription": subscriptions.present(sub, product, plan, merchant.business_name), "replayed": False}

    reference = payments.new_reference("ORD")
    charge = await payments.charge(
        db, customer=user, wallet=wallet, merchant=merchant, amount=plan.price, currency=plan.currency,
        product="marketplace_sale", kind="marketplace_sale", description=f"Marketplace order {reference}",
        title=f"{product.name}", details={"order_reference": reference, "product_id": str(product.id)})
    order = MarketplaceOrder(reference=reference, customer_id=user.id, merchant_id=merchant.id, product_id=product.id,
                             plan_id=plan.id, kind="purchase", status="paid", currency=plan.currency,
                             amount=plan.price, fee=charge.fee, fee_rule_id=charge.fee_rule_id, wallet_id=wallet.id,
                             journal_entry_id=charge.entry_id, idempotency_key=key)
    db.add(order)
    await db.flush()
    await deliver_automatically(db, order, product)
    await _notify_merchant_paid(db, order, product)
    return {"order": await order_dict(db, order, for_customer=True), "subscription": None, "replayed": False}


async def deliver_automatically(db: AsyncSession, order: MarketplaceOrder, product: MarketplaceProduct) -> None:
    """Called only after the order's ledger entry exists."""
    from app.merchants import webhooks_out

    await webhooks_out.emit(db, order.merchant_id, "order.paid", {
        "orderId": str(order.id), "reference": order.reference, "productId": str(order.product_id),
        "planId": str(order.plan_id), "customerId": str(order.customer_id), "amount": str(order.amount),
        "fee": str(order.fee), "currency": order.currency, "kind": order.kind,
        "subscriptionId": str(order.subscription_id) if order.subscription_id else None})
    if product.delivery_method in AUTO_DELIVERY and product.delivery_details:
        order.fulfilment_status, order.delivery, order.fulfilled_at = "delivered", product.delivery_details, _now()
        await webhooks_out.emit(db, order.merchant_id, "order.completed", {"orderId": str(order.id),
                                                                         "reference": order.reference})
    await db.flush()


async def _notify_merchant_paid(db: AsyncSession, order: MarketplaceOrder, product: MarketplaceProduct) -> None:
    from app.models.enums import NotificationType
    from app.services import notification_service

    try:
        await notification_service.create_notification(
            db, order.customer_id, NotificationType.SUCCESS, "Purchase successful",
            f"{product.name}: {order.currency} {order.amount:.2f}. Receipt {order.reference}.",
            related_id=str(order.id), related_type="marketplace_order")
    except Exception:
        pass


async def fulfil(db: AsyncSession, merchant: Merchant, order_id, *, delivery: str) -> MarketplaceOrder:
    """The merchant delivers (dashboard or API) what the buyer needs: access link, key or instructions."""
    from app.merchants import webhooks_out

    order = await db.get(MarketplaceOrder, _uuid(order_id, "Order"))
    if order is None or order.merchant_id != merchant.id:
        raise ApiError("Order not found", status_code=404)
    if order.status != "paid":
        raise ApiError(f"This order is {order.status}")
    text = (delivery or "").strip()
    if len(text) < 4:
        raise ApiError("Say what the customer receives (link, key or instructions)")
    order.fulfilment_status, order.delivery, order.fulfilled_at = "delivered", text[:4000], _now()
    await webhooks_out.emit(db, merchant.id, "order.completed", {"orderId": str(order.id), "reference": order.reference})
    await db.flush()
    return order


async def refund_order(db: AsyncSession, merchant: Merchant, order_id, *, reason: str,
                       amount=None, notify: bool = True) -> MarketplaceOrder:
    from app.merchants import webhooks_out

    order = await db.get(MarketplaceOrder, _uuid(order_id, "Order"))
    if order is None or order.merchant_id != merchant.id:
        raise ApiError("Order not found", status_code=404)
    if len((reason or "").strip()) < 4:
        raise ApiError("Give a reason for the refund")
    refunded = await payments.refund(db, order, reason=reason.strip(), amount=amount)
    await webhooks_out.emit(db, merchant.id, "payment.refunded", {
        "orderId": str(order.id), "reference": order.reference, "amount": str(refunded),
        "refundedTotal": str(order.refunded_amount), "currency": order.currency, "full": order.status == "refunded"})
    if notify:
        from app.models.enums import NotificationType
        from app.services import notification_service

        await notification_service.create_notification(
            db, order.customer_id, NotificationType.SUCCESS, "Refund processed",
            f"{order.currency} {refunded:.2f} for order {order.reference} is back in your wallet.",
            related_id=str(order.id), related_type="marketplace_order")
    return order


# ─── refund requests ────────────────────────────────────────────────────────

ESCALATE_AFTER_DAYS = 5
# Abuse controls on customer refund requests (the merchant can always refund voluntarily):
MAX_REQUESTS_PER_30_DAYS = 3      # every request counts, including cancelled ones
MAX_REFUNDS_PER_90_DAYS = 3       # beyond this, refunds go through BukkaPay support (risk event logged)


def refund_request_dict(r, order: MarketplaceOrder | None = None) -> dict:
    return {"id": str(r.id), "orderId": str(r.order_id), "orderReference": order.reference if order else None,
            "amount": str(r.amount), "currency": order.currency if order else None, "reason": r.reason,
            "status": r.status, "withinPolicy": r.within_policy, "response": r.response,
            "createdAt": r.created_at.isoformat() if r.created_at else None,
            "decidedAt": r.decided_at.isoformat() if r.decided_at else None}


async def request_refund(db: AsyncSession, user: User, order_id, *, reason: str, amount=None):
    from datetime import timedelta

    from app.models.commerce import MarketplaceRefundRequest

    order = await db.get(MarketplaceOrder, _uuid(order_id, "Order"))
    if order is None or order.customer_id != user.id:
        raise ApiError("Order not found", status_code=404)
    if order.status != "paid":
        raise ApiError("This order is already refunded")
    remaining = order.amount - (order.refunded_amount or Decimal("0.00"))
    x = remaining if amount in (None, "") else posting.parse_amount(str(amount), field="amount")
    if x <= 0 or x > remaining:
        raise ApiError(f"You can ask for up to {order.currency} {remaining:.2f}")
    text = (reason or "").strip()
    if len(text) < 10:
        raise ApiError("Tell the seller why (at least 10 characters)")
    # 1. Inside the product's refund window only (shown before purchase); no window = no requests.
    product = await db.get(MarketplaceProduct, order.product_id)
    days = product.refund_days if product else 0
    if days <= 0:
        raise ApiError("This product has no refund window. Contact the seller if something is wrong.", status_code=403)
    within = order.created_at + timedelta(days=days) >= _now()
    if not within:
        raise ApiError(f"The {days}-day refund window for this order has ended.", status_code=403)
    # 2. One request per order, ever (cancelling doesn't reset it).
    earlier = (await db.execute(select(MarketplaceRefundRequest.status).where(
        MarketplaceRefundRequest.order_id == order.id))).scalars().first()
    if earlier is not None:
        raise ApiError("You've already asked for a refund on this order.", status_code=409)
    # 3. Requests per customer.
    recent = (await db.execute(select(func.count(MarketplaceRefundRequest.id)).where(
        MarketplaceRefundRequest.customer_id == user.id,
        MarketplaceRefundRequest.created_at >= _now() - timedelta(days=30)))).scalar_one()
    if recent >= MAX_REQUESTS_PER_30_DAYS:
        raise ApiError("You've reached the limit of refund requests for now. Contact BukkaPay support.",
                       status_code=429)
    # 4. Repeated refunds: route to support and flag for compliance.
    refunds = (await db.execute(select(func.count(MarketplaceOrder.id)).where(
        MarketplaceOrder.customer_id == user.id, MarketplaceOrder.refunded_amount > 0,
        MarketplaceOrder.refunded_at >= _now() - timedelta(days=90)))).scalar_one()
    if refunds >= MAX_REFUNDS_PER_90_DAYS:
        from app.db.base import get_session_factory
        from app.models.platform import RiskEvent

        async with get_session_factory()() as risk_db:  # own transaction: the refusal below rolls back `db`
            risk_db.add(RiskEvent(user_id=user.id, rule="marketplace_refund_frequency", severity="medium", score=40,
                                  reference=order.reference, details={"refunds_90d": refunds}))
            await risk_db.commit()
        raise ApiError("Please contact BukkaPay support about this refund.", status_code=403)
    r = MarketplaceRefundRequest(order_id=order.id, customer_id=user.id, merchant_id=order.merchant_id, amount=x,
                                 reason=text[:2000], status="open", within_policy=within)
    db.add(r)
    await db.flush()
    merchant = await db.get(Merchant, order.merchant_id)
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, merchant.user_id, NotificationType.WARNING, "Refund requested",
        f"Order {order.reference}: {order.currency} {x:.2f}. Reply within {ESCALATE_AFTER_DAYS} days.",
        related_id=str(r.id), related_type="refund_request")
    return r


async def own_refund_request(db: AsyncSession, merchant: Merchant, request_id):
    from app.models.commerce import MarketplaceRefundRequest

    r = await db.get(MarketplaceRefundRequest, _uuid(request_id, "Refund request"))
    if r is None or r.merchant_id != merchant.id:
        raise ApiError("Refund request not found", status_code=404)
    return r


async def decide_refund_request(db: AsyncSession, r, *, approve: bool, response: str | None, by: str,
                                amount=None, merchant: Merchant | None = None):
    if r.status not in ("open", "escalated"):
        raise ApiError(f"This request is {r.status}")
    order = await db.get(MarketplaceOrder, r.order_id)
    merchant = merchant or await db.get(Merchant, r.merchant_id)
    note = (response or "").strip()
    if approve:
        x = r.amount if amount in (None, "") else posting.parse_amount(str(amount), field="amount")
        if x > r.amount:
            raise ApiError("You can't refund more than was asked")
        await refund_order(db, merchant, order.id, reason=f"Refund request: {r.reason[:100]}", amount=x, notify=False)
        r.status = "approved"
    else:
        if len(note) < 10:
            raise ApiError("Explain the decision to the customer (at least 10 characters)")
        r.status = "declined"
    r.response, r.decided_at, r.decided_by = note[:2000] or None, _now(), by[:60]
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, r.customer_id, NotificationType.SUCCESS if approve else NotificationType.INFO,
        "Refund approved" if approve else "Refund declined",
        (f"{order.currency} {order.refunded_amount:.2f} refunded for order {order.reference}." if approve else
         f"Order {order.reference}: {note[:200]} You can contact BukkaPay support if you disagree."),
        related_id=str(r.id), related_type="refund_request")
    await db.flush()
    return r


async def escalate_stale_refund_requests(db: AsyncSession) -> int:
    from datetime import timedelta

    from sqlalchemy import update

    from app.models.commerce import MarketplaceRefundRequest

    result = await db.execute(update(MarketplaceRefundRequest).where(
        MarketplaceRefundRequest.status == "open",
        MarketplaceRefundRequest.created_at < _now() - timedelta(days=ESCALATE_AFTER_DAYS)).values(status="escalated"))
    return result.rowcount or 0


async def order_dict(db: AsyncSession, order: MarketplaceOrder, *, for_customer: bool) -> dict:
    product = await db.get(MarketplaceProduct, order.product_id)
    plan = await db.get(MarketplacePlan, order.plan_id)
    out = {
        "id": str(order.id), "reference": order.reference, "kind": order.kind, "status": order.status,
        "currency": order.currency, "amount": str(order.amount),
        "product": {"id": str(order.product_id), "name": product.name if product else None,
                    "logoUrl": product.logo_url if product else None},
        "plan": plan_dict(plan) if plan else None, "fulfilmentStatus": order.fulfilment_status,
        "createdAt": order.created_at.isoformat() if order.created_at else None,
        "fulfilledAt": order.fulfilled_at.isoformat() if order.fulfilled_at else None,
        "refundedAt": order.refunded_at.isoformat() if order.refunded_at else None,
        "refundedAmount": str(order.refunded_amount or 0),
        "subscriptionId": str(order.subscription_id) if order.subscription_id else None,
        "refundPolicy": product.refund_policy if product else None,
    }
    from app.models.commerce import MarketplaceRefundRequest

    req = (await db.execute(select(MarketplaceRefundRequest).where(MarketplaceRefundRequest.order_id == order.id)
                            .order_by(MarketplaceRefundRequest.created_at.desc()).limit(1))).scalar_one_or_none()
    out["refundRequest"] = refund_request_dict(req) if req is not None else None  # the latest one, to show / withdraw
    if for_customer:
        out["delivery"] = order.delivery if order.fulfilment_status == "delivered" and order.status == "paid" else None
    else:
        customer = await db.get(User, order.customer_id)
        out.update({"fee": str(order.fee), "net": str(order.amount - order.fee),
                    "customer": {"id": str(order.customer_id), "name": customer.name if customer else None,
                                 "email": customer.email if customer else None},
                    "refundReason": order.refund_reason, "delivered": order.delivery})
    return out


async def add_review(db: AsyncSession, user: User, product_id, *, rating: int, comment: str | None) -> MarketplaceReview:
    pid = _uuid(product_id, "Product")
    bought = (await db.execute(select(MarketplaceOrder.id).where(
        MarketplaceOrder.customer_id == user.id, MarketplaceOrder.product_id == pid,
        MarketplaceOrder.status == "paid"))).first()
    if bought is None:
        raise ApiError("Only customers who bought this product can review it", status_code=403)
    if not 1 <= int(rating) <= 5:
        raise ApiError("Rating is 1 to 5")
    r = (await db.execute(select(MarketplaceReview).where(MarketplaceReview.product_id == pid,
                                                          MarketplaceReview.customer_id == user.id))).scalar_one_or_none()
    if r is None:
        r = MarketplaceReview(product_id=pid, customer_id=user.id, status="visible", rating=int(rating))
        db.add(r)
    r.rating, r.comment = int(rating), (comment or "").strip()[:1000] or None
    await db.flush()
    return r


def money(value: Decimal) -> str:
    return f"{value:.2f}"
