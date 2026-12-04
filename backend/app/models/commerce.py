"""Digital marketplace and customer subscriptions (app.commerce).

Sellers are existing merchants (merchants table), approved separately for the
marketplace. Money only moves through the existing ledger: a purchase or a
renewal is one balanced journal entry — customer wallet debit, merchant
payable credit, BukkaPay fee revenue credit. No new wallets, no second ledger.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk

Amount = Numeric(14, 2)


def _fk(table: str, ondelete: str = "RESTRICT"):
    return ForeignKey(f"{table}.id", ondelete=ondelete)


class _Stamped:
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


# ─── Marketplace ────────────────────────────────────────────────────────────


class MarketplaceCategory(Base, _Stamped):
    __tablename__ = "marketplace_categories"

    id: Mapped[UUIDPk]
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    icon: Mapped[str | None] = mapped_column(String(60))
    sort: Mapped[int] = mapped_column(Integer, default=100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


SELLER_STATUSES = ("pending", "approved", "rejected", "suspended")


class MarketplaceSeller(Base, _Stamped):
    """A merchant's application to sell on the marketplace, decided by an admin."""

    __tablename__ = "marketplace_sellers"
    __table_args__ = (
        CheckConstraint("status IN ('pending','approved','rejected','suspended')", name="ck_marketplace_sellers_status"),
    )

    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants", "CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    display_name: Mapped[str] = mapped_column(Text)
    about: Mapped[str | None] = mapped_column(Text)
    website: Mapped[str | None] = mapped_column(Text)
    support_email: Mapped[str] = mapped_column(Text)
    logo_url: Mapped[str | None] = mapped_column(Text)
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[OptionalTimestamp]
    terms_accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


PRODUCT_STATUSES = ("draft", "pending_review", "published", "rejected", "suspended", "archived")
DELIVERY_METHODS = ("access_link", "download", "license_key", "merchant_api", "manual")


class MarketplaceProduct(Base, _Stamped):
    __tablename__ = "marketplace_products"
    __table_args__ = (
        CheckConstraint("status IN ('draft','pending_review','published','rejected','suspended','archived')",
                        name="ck_marketplace_products_status"),
        CheckConstraint("product_type IN ('one_time','subscription')", name="ck_marketplace_products_type"),
        CheckConstraint("delivery_method IN ('access_link','download','license_key','merchant_api','manual')",
                        name="ck_marketplace_products_delivery"),
        CheckConstraint("refund_days BETWEEN 0 AND 365", name="ck_marketplace_products_refund_days"),
        Index("ix_marketplace_products_status_category", "status", "category_id"),
    )

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants", "CASCADE"), index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_categories"))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(Text)
    tagline: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    logo_url: Mapped[str | None] = mapped_column(Text)
    images: Mapped[list] = mapped_column(JSONB, default=list)
    product_type: Mapped[str] = mapped_column(String(14))
    currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    delivery_method: Mapped[str] = mapped_column(String(14))
    # Shown to the buyer after payment only (an access URL, download link or instructions).
    delivery_details: Mapped[str | None] = mapped_column(Text)
    terms_url: Mapped[str | None] = mapped_column(Text)
    refund_days: Mapped[int] = mapped_column(Integer, default=0)
    refund_policy: Mapped[str] = mapped_column(Text)
    featured: Mapped[bool] = mapped_column(Boolean, default=False)
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[OptionalTimestamp]
    published_at: Mapped[OptionalTimestamp]


class MarketplacePlan(Base, _Stamped):
    """A price for a product: one-time, or recurring every `interval_count` `interval`s."""

    __tablename__ = "marketplace_plans"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_marketplace_plans_price"),
        CheckConstraint("interval IN ('one_time','week','month','year')", name="ck_marketplace_plans_interval"),
        CheckConstraint("interval_count BETWEEN 1 AND 12", name="ck_marketplace_plans_interval_count"),
        CheckConstraint("trial_days BETWEEN 0 AND 90", name="ck_marketplace_plans_trial"),
    )

    id: Mapped[UUIDPk]
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_products", "CASCADE"),
                                                  index=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(Amount)
    currency: Mapped[str] = mapped_column(String(3), ForeignKey("currencies.code"))
    interval: Mapped[str] = mapped_column(String(10))
    interval_count: Mapped[int] = mapped_column(Integer, default=1)
    trial_days: Mapped[int] = mapped_column(Integer, default=0)
    features: Mapped[list] = mapped_column(JSONB, default=list)
    sort: Mapped[int] = mapped_column(Integer, default=100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


ORDER_STATUSES = ("paid", "refunded", "failed")
FULFILMENT_STATUSES = ("pending", "delivered", "failed")


class MarketplaceOrder(Base, _Stamped):
    """One payment for a product: a purchase, a subscription's first payment or a renewal.
    Created only together with its journal entry (status 'paid'), or as 'failed' (no money moved)."""

    __tablename__ = "marketplace_orders"
    __table_args__ = (
        CheckConstraint("status IN ('paid','refunded','failed')", name="ck_marketplace_orders_status"),
        CheckConstraint("fulfilment_status IN ('pending','delivered','failed')", name="ck_marketplace_orders_fulfil"),
        CheckConstraint("kind IN ('purchase','subscription_start','subscription_renewal')",
                        name="ck_marketplace_orders_kind"),
        CheckConstraint("amount > 0 AND fee >= 0 AND fee <= amount", name="ck_marketplace_orders_amounts"),
        CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount", name="ck_marketplace_orders_refunded"),
        UniqueConstraint("customer_id", "idempotency_key", name="uq_marketplace_orders_idempotency"),
        Index("ix_marketplace_orders_merchant_created", "merchant_id", "created_at"),
        Index("ix_marketplace_orders_customer_created", "customer_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users"))
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants"))
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_products"))
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_plans"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("subscriptions"), index=True)
    kind: Mapped[str] = mapped_column(String(22))
    status: Mapped[str] = mapped_column(String(10))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Amount)
    fee: Mapped[Decimal] = mapped_column(Amount, default=Decimal("0.00"))
    fee_rule_id: Mapped[str | None] = mapped_column(String(40))
    wallet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("wallet_cards"))
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("journal_entries"))
    refund_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("journal_entries"))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    fulfilment_status: Mapped[str] = mapped_column(String(10), default="pending")
    delivery: Mapped[str | None] = mapped_column(Text)  # what the buyer sees once delivered
    fulfilled_at: Mapped[OptionalTimestamp]
    # Partial refunds add up here; the order becomes 'refunded' when it reaches the amount.
    refunded_amount: Mapped[Decimal] = mapped_column(Amount, default=Decimal("0.00"), server_default="0")
    refunded_at: Mapped[OptionalTimestamp]
    refund_reason: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)


class MarketplaceReview(Base, _Stamped):
    __tablename__ = "marketplace_reviews"
    __table_args__ = (
        UniqueConstraint("product_id", "customer_id", name="uq_marketplace_reviews_one_per_customer"),
        CheckConstraint("rating BETWEEN 1 AND 5", name="ck_marketplace_reviews_rating"),
        CheckConstraint("status IN ('visible','hidden')", name="ck_marketplace_reviews_status"),
    )

    id: Mapped[UUIDPk]
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_products", "CASCADE"),
                                                  index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users", "CASCADE"))
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), default="visible")


# ─── Subscriptions ──────────────────────────────────────────────────────────

SUBSCRIPTION_STATUSES = ("trialing", "active", "past_due", "cancelled", "expired")


class Subscription(Base, _Stamped):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("status IN ('trialing','active','past_due','cancelled','expired')",
                        name="ck_subscriptions_status"),
        CheckConstraint("payment_method IN ('wallet','card')", name="ck_subscriptions_payment_method"),
        Index("ix_subscriptions_due", "status", "next_billing_at"),
        Index("uq_subscriptions_one_live_per_product", "customer_id", "product_id", unique=True,
              postgresql_where=text("status IN ('trialing','active','past_due')")),
    )

    id: Mapped[UUIDPk]
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users"), index=True)
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants"), index=True)
    product_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_products"))
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_plans"))
    mandate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("subscription_mandates"))
    status: Mapped[str] = mapped_column(String(10))
    payment_method: Mapped[str] = mapped_column(String(8), default="wallet")
    wallet_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("wallet_cards"))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Amount)
    interval: Mapped[str] = mapped_column(String(10))
    interval_count: Mapped[int] = mapped_column(Integer, default=1)
    current_period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_billing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_end: Mapped[OptionalTimestamp]
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, default=False)
    cancelled_at: Mapped[OptionalTimestamp]
    cancelled_by: Mapped[str | None] = mapped_column(String(10))  # customer | merchant | system | admin
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    grace_until: Mapped[OptionalTimestamp]
    pending_plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("marketplace_plans"))
    reminder_sent_for: Mapped[OptionalTimestamp]


class SubscriptionMandate(Base):
    """The customer's explicit authorisation to be charged: the exact wording they accepted, the most
    that may be taken per period, and where it was accepted. Immutable except revocation."""

    __tablename__ = "subscription_mandates"

    id: Mapped[UUIDPk]
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users"), index=True)
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants"))
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_plans"))
    max_amount: Mapped[Decimal] = mapped_column(Amount)
    currency: Mapped[str] = mapped_column(String(3))
    interval: Mapped[str] = mapped_column(String(10))
    interval_count: Mapped[int] = mapped_column(Integer)
    payment_method: Mapped[str] = mapped_column(String(8))
    wording: Mapped[str] = mapped_column(Text)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(Text)
    platform: Mapped[str | None] = mapped_column(String(10))
    revoked_at: Mapped[OptionalTimestamp]
    revoked_by: Mapped[str | None] = mapped_column(String(10))


class SubscriptionInvoice(Base):
    __tablename__ = "subscription_invoices"
    __table_args__ = (
        CheckConstraint("status IN ('open','paid','void','uncollectible')", name="ck_subscription_invoices_status"),
        UniqueConstraint("subscription_id", "period_start", name="uq_subscription_invoices_period"),
    )

    id: Mapped[UUIDPk]
    number: Mapped[str] = mapped_column(String(24), unique=True)
    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("subscriptions"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users"), index=True)
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants"), index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column(Amount)
    fee: Mapped[Decimal] = mapped_column(Amount, default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(String(14), default="open")
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("marketplace_orders"))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    issued_at: Mapped[CreatedAt]
    paid_at: Mapped[OptionalTimestamp]


class SubscriptionPaymentAttempt(Base):
    __tablename__ = "subscription_payment_attempts"
    __table_args__ = (
        CheckConstraint("status IN ('succeeded','failed')", name="ck_subscription_attempts_status"),
        UniqueConstraint("invoice_id", "attempt_no", name="uq_subscription_attempts_no"),
    )

    id: Mapped[UUIDPk]
    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("subscription_invoices"), index=True)
    attempt_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), _fk("marketplace_orders"))
    created_at: Mapped[CreatedAt]


class SubscriptionEvent(Base):
    __tablename__ = "subscription_events"

    id: Mapped[UUIDPk]
    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("subscriptions", "CASCADE"),
                                                       index=True)
    type: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(10))  # customer | merchant | system | admin
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[CreatedAt]


REFUND_REQUEST_STATUSES = ("open", "approved", "declined", "escalated", "cancelled")


class MarketplaceRefundRequest(Base, _Stamped):
    """A customer asks the merchant for a refund. The merchant approves (full or part) or declines with a
    reason; an unanswered request escalates to BukkaPay support after ESCALATE_AFTER_DAYS."""

    __tablename__ = "marketplace_refund_requests"
    __table_args__ = (
        CheckConstraint("status IN ('open','approved','declined','escalated','cancelled')",
                        name="ck_marketplace_refund_requests_status"),
        CheckConstraint("amount > 0", name="ck_marketplace_refund_requests_amount"),
        Index("uq_marketplace_refund_requests_open", "order_id", unique=True,
              postgresql_where=text("status IN ('open','escalated')")),
    )

    id: Mapped[UUIDPk]
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("marketplace_orders"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("users"))
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), _fk("merchants"), index=True)
    amount: Mapped[Decimal] = mapped_column(Amount)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="open")
    within_policy: Mapped[bool] = mapped_column(Boolean, default=False)  # asked inside the product's refund window
    response: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[OptionalTimestamp]
    decided_by: Mapped[str | None] = mapped_column(String(60))
