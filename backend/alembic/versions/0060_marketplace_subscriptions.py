"""Digital marketplace and customer subscriptions: categories (seeded), sellers, products, plans, orders, reviews,
subscriptions, mandates, invoices, payment attempts, events. Money stays on the existing ledger (orders point at
journal entries). Additive; RLS on.

Revision ID: 0060_marketplace_subscriptions
Revises: 0059_feature_flags
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0060_marketplace_subscriptions'
down_revision: Union[str, None] = '0059_feature_flags'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()
TS = sa.DateTime(timezone=True)
AMT = sa.Numeric(14, 2)

CATEGORIES = [
    ("ai-tools", "AI Tools", "sparkles-outline", 10),
    ("software-saas", "Software & SaaS", "cloud-outline", 20),
    ("developer-tools", "Developer Tools", "code-slash-outline", 30),
    ("website-hosting", "Website Hosting", "server-outline", 40),
    ("domains-infrastructure", "Domains & Digital Infrastructure", "globe-outline", 50),
    ("design-tools", "Design Tools", "color-palette-outline", 60),
    ("productivity", "Productivity Software", "checkmark-done-outline", 70),
    ("online-education", "Online Education", "school-outline", 80),
    ("digital-courses", "Digital Courses", "play-circle-outline", 90),
    ("business-services", "Business Services", "briefcase-outline", 100),
    ("digital-downloads", "Digital Downloads", "download-outline", 110),
    ("other-digital", "Other Digital Products", "apps-outline", 120),
]


def _id():
    return sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _stamps():
    return [sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False)]


def _fk(name, table, ondelete="RESTRICT", nullable=False):
    return sa.Column(name, UUID, sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable)


def upgrade() -> None:
    cats = op.create_table(
        "marketplace_categories", _id(),
        sa.Column("slug", sa.String(60), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("icon", sa.String(60)),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        *_stamps(),
    )
    op.bulk_insert(cats, [{"slug": s, "name": n, "icon": i, "sort": o, "active": True} for s, n, i, o in CATEGORIES])

    op.create_table(
        "marketplace_sellers",
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("about", sa.Text()), sa.Column("website", sa.Text()),
        sa.Column("support_email", sa.Text(), nullable=False), sa.Column("logo_url", sa.Text()),
        sa.Column("review_note", sa.Text()), sa.Column("reviewed_by", UUID), sa.Column("reviewed_at", TS),
        sa.Column("terms_accepted_at", TS, nullable=False),
        *_stamps(),
        sa.CheckConstraint("status IN ('pending','approved','rejected','suspended')", name="ck_marketplace_sellers_status"),
    )

    op.create_table(
        "marketplace_products", _id(),
        _fk("merchant_id", "merchants", "CASCADE"), _fk("category_id", "marketplace_categories"),
        sa.Column("slug", sa.String(80), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False), sa.Column("tagline", sa.Text()),
        sa.Column("description", sa.Text(), nullable=False), sa.Column("logo_url", sa.Text()),
        sa.Column("images", JSONB, nullable=False),
        sa.Column("product_type", sa.String(14), nullable=False),
        sa.Column("currency", sa.String(3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("delivery_method", sa.String(14), nullable=False), sa.Column("delivery_details", sa.Text()),
        sa.Column("terms_url", sa.Text()), sa.Column("refund_days", sa.Integer(), nullable=False),
        sa.Column("refund_policy", sa.Text(), nullable=False), sa.Column("featured", sa.Boolean(), nullable=False),
        sa.Column("review_note", sa.Text()), sa.Column("reviewed_by", UUID), sa.Column("reviewed_at", TS),
        sa.Column("published_at", TS),
        *_stamps(),
        sa.CheckConstraint("status IN ('draft','pending_review','published','rejected','suspended','archived')",
                           name="ck_marketplace_products_status"),
        sa.CheckConstraint("product_type IN ('one_time','subscription')", name="ck_marketplace_products_type"),
        sa.CheckConstraint("delivery_method IN ('access_link','download','license_key','merchant_api','manual')",
                           name="ck_marketplace_products_delivery"),
        sa.CheckConstraint("refund_days BETWEEN 0 AND 365", name="ck_marketplace_products_refund_days"),
    )
    op.create_index("ix_marketplace_products_merchant_id", "marketplace_products", ["merchant_id"])
    op.create_index("ix_marketplace_products_status_category", "marketplace_products", ["status", "category_id"])

    op.create_table(
        "marketplace_plans", _id(),
        _fk("product_id", "marketplace_products", "CASCADE"),
        sa.Column("name", sa.Text(), nullable=False), sa.Column("description", sa.Text()),
        sa.Column("price", AMT, nullable=False),
        sa.Column("currency", sa.String(3), sa.ForeignKey("currencies.code"), nullable=False),
        sa.Column("interval", sa.String(10), nullable=False), sa.Column("interval_count", sa.Integer(), nullable=False),
        sa.Column("trial_days", sa.Integer(), nullable=False), sa.Column("features", JSONB, nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False), sa.Column("active", sa.Boolean(), nullable=False),
        *_stamps(),
        sa.CheckConstraint("price > 0", name="ck_marketplace_plans_price"),
        sa.CheckConstraint("interval IN ('one_time','week','month','year')", name="ck_marketplace_plans_interval"),
        sa.CheckConstraint("interval_count BETWEEN 1 AND 12", name="ck_marketplace_plans_interval_count"),
        sa.CheckConstraint("trial_days BETWEEN 0 AND 90", name="ck_marketplace_plans_trial"),
    )
    op.create_index("ix_marketplace_plans_product_id", "marketplace_plans", ["product_id"])

    op.create_table(
        "subscription_mandates", _id(),
        _fk("customer_id", "users"), _fk("merchant_id", "merchants"), _fk("plan_id", "marketplace_plans"),
        sa.Column("max_amount", AMT, nullable=False), sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("interval", sa.String(10), nullable=False), sa.Column("interval_count", sa.Integer(), nullable=False),
        sa.Column("payment_method", sa.String(8), nullable=False), sa.Column("wording", sa.Text(), nullable=False),
        sa.Column("accepted_at", TS, nullable=False), sa.Column("ip", sa.String(64)), sa.Column("user_agent", sa.Text()),
        sa.Column("platform", sa.String(10)), sa.Column("revoked_at", TS), sa.Column("revoked_by", sa.String(10)),
    )
    op.create_index("ix_subscription_mandates_customer_id", "subscription_mandates", ["customer_id"])

    op.create_table(
        "subscriptions", _id(),
        _fk("customer_id", "users"), _fk("merchant_id", "merchants"), _fk("product_id", "marketplace_products"),
        _fk("plan_id", "marketplace_plans"), _fk("mandate_id", "subscription_mandates"),
        sa.Column("status", sa.String(10), nullable=False), sa.Column("payment_method", sa.String(8), nullable=False),
        _fk("wallet_id", "wallet_cards"),
        sa.Column("currency", sa.String(3), nullable=False), sa.Column("amount", AMT, nullable=False),
        sa.Column("interval", sa.String(10), nullable=False), sa.Column("interval_count", sa.Integer(), nullable=False),
        sa.Column("current_period_start", TS, nullable=False), sa.Column("current_period_end", TS, nullable=False),
        sa.Column("next_billing_at", TS), sa.Column("trial_end", TS),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False), sa.Column("cancelled_at", TS),
        sa.Column("cancelled_by", sa.String(10)), sa.Column("cancel_reason", sa.Text()),
        sa.Column("failed_attempts", sa.Integer(), nullable=False), sa.Column("grace_until", TS),
        _fk("pending_plan_id", "marketplace_plans", nullable=True), sa.Column("reminder_sent_for", TS),
        *_stamps(),
        sa.CheckConstraint("status IN ('trialing','active','past_due','cancelled','expired')", name="ck_subscriptions_status"),
        sa.CheckConstraint("payment_method IN ('wallet','card')", name="ck_subscriptions_payment_method"),
    )
    op.create_index("ix_subscriptions_customer_id", "subscriptions", ["customer_id"])
    op.create_index("ix_subscriptions_merchant_id", "subscriptions", ["merchant_id"])
    op.create_index("ix_subscriptions_due", "subscriptions", ["status", "next_billing_at"])
    op.create_index("uq_subscriptions_one_live_per_product", "subscriptions", ["customer_id", "product_id"], unique=True,
                    postgresql_where=sa.text("status IN ('trialing','active','past_due')"))

    op.create_table(
        "marketplace_orders", _id(),
        sa.Column("reference", sa.String(24), nullable=False, unique=True),
        _fk("customer_id", "users"), _fk("merchant_id", "merchants"), _fk("product_id", "marketplace_products"),
        _fk("plan_id", "marketplace_plans"), _fk("subscription_id", "subscriptions", nullable=True),
        sa.Column("kind", sa.String(22), nullable=False), sa.Column("status", sa.String(10), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False), sa.Column("amount", AMT, nullable=False),
        sa.Column("fee", AMT, nullable=False), sa.Column("fee_rule_id", sa.String(40)),
        _fk("wallet_id", "wallet_cards"), _fk("journal_entry_id", "journal_entries", nullable=True),
        _fk("refund_entry_id", "journal_entries", nullable=True),
        sa.Column("idempotency_key", sa.String(80), nullable=False),
        sa.Column("fulfilment_status", sa.String(10), nullable=False), sa.Column("delivery", sa.Text()),
        sa.Column("fulfilled_at", TS), sa.Column("refunded_at", TS), sa.Column("refund_reason", sa.Text()),
        sa.Column("failure_reason", sa.Text()),
        *_stamps(),
        sa.CheckConstraint("status IN ('paid','refunded','failed')", name="ck_marketplace_orders_status"),
        sa.CheckConstraint("fulfilment_status IN ('pending','delivered','failed')", name="ck_marketplace_orders_fulfil"),
        sa.CheckConstraint("kind IN ('purchase','subscription_start','subscription_renewal')",
                           name="ck_marketplace_orders_kind"),
        sa.CheckConstraint("amount > 0 AND fee >= 0 AND fee <= amount", name="ck_marketplace_orders_amounts"),
        sa.UniqueConstraint("customer_id", "idempotency_key", name="uq_marketplace_orders_idempotency"),
    )
    op.create_index("ix_marketplace_orders_subscription_id", "marketplace_orders", ["subscription_id"])
    op.create_index("ix_marketplace_orders_merchant_created", "marketplace_orders", ["merchant_id", "created_at"])
    op.create_index("ix_marketplace_orders_customer_created", "marketplace_orders", ["customer_id", "created_at"])

    op.create_table(
        "marketplace_reviews", _id(),
        _fk("product_id", "marketplace_products", "CASCADE"), _fk("customer_id", "users", "CASCADE"),
        sa.Column("rating", sa.Integer(), nullable=False), sa.Column("comment", sa.Text()),
        sa.Column("status", sa.String(8), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("product_id", "customer_id", name="uq_marketplace_reviews_one_per_customer"),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name="ck_marketplace_reviews_rating"),
        sa.CheckConstraint("status IN ('visible','hidden')", name="ck_marketplace_reviews_status"),
    )
    op.create_index("ix_marketplace_reviews_product_id", "marketplace_reviews", ["product_id"])

    op.create_table(
        "subscription_invoices", _id(),
        sa.Column("number", sa.String(24), nullable=False, unique=True),
        _fk("subscription_id", "subscriptions"), _fk("customer_id", "users"), _fk("merchant_id", "merchants"),
        sa.Column("period_start", TS, nullable=False), sa.Column("period_end", TS, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False), sa.Column("amount", AMT, nullable=False),
        sa.Column("fee", AMT, nullable=False), sa.Column("status", sa.String(14), nullable=False),
        _fk("order_id", "marketplace_orders", nullable=True), sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("issued_at", TS, server_default=sa.func.now(), nullable=False), sa.Column("paid_at", TS),
        sa.CheckConstraint("status IN ('open','paid','void','uncollectible')", name="ck_subscription_invoices_status"),
        sa.UniqueConstraint("subscription_id", "period_start", name="uq_subscription_invoices_period"),
    )
    for col in ("subscription_id", "customer_id", "merchant_id"):
        op.create_index(f"ix_subscription_invoices_{col}", "subscription_invoices", [col])

    op.create_table(
        "subscription_payment_attempts", _id(),
        _fk("invoice_id", "subscription_invoices"), sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False), sa.Column("failure_reason", sa.Text()),
        _fk("order_id", "marketplace_orders", nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('succeeded','failed')", name="ck_subscription_attempts_status"),
        sa.UniqueConstraint("invoice_id", "attempt_no", name="uq_subscription_attempts_no"),
    )
    op.create_index("ix_subscription_payment_attempts_invoice_id", "subscription_payment_attempts", ["invoice_id"])

    op.create_table(
        "subscription_events", _id(),
        _fk("subscription_id", "subscriptions", "CASCADE"),
        sa.Column("type", sa.String(40), nullable=False), sa.Column("actor", sa.String(10), nullable=False),
        sa.Column("data", JSONB, nullable=False),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_subscription_events_subscription_id", "subscription_events", ["subscription_id"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for t in ("subscription_events", "subscription_payment_attempts", "subscription_invoices", "marketplace_reviews",
              "marketplace_orders", "subscriptions", "subscription_mandates", "marketplace_plans",
              "marketplace_products", "marketplace_sellers", "marketplace_categories"):
        op.drop_table(t)
