"""Feature flags: central, server-side availability for every new ecosystem feature (status, KYC level, account
type, countries, currencies, platforms). Seeds the known features in a safe state (coming soon / disabled).
Additive; RLS on.

Revision ID: 0059_feature_flags
Revises: 0058_contact_change_requests
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0059_feature_flags'
down_revision: Union[str, None] = '0058_contact_change_requests'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copy of the seed at the time of this migration (later changes are admin edits, not code).
SEED = [
    ("marketplace", "Digital Marketplace", "commerce", "coming_soon", 0, ["personal"], [], [],
     "Customers browse and buy digital products and subscriptions from approved merchants.",
     "Turn on when sellers and products have been approved and fee rules are published."),
    ("marketplace.checkout", "Marketplace checkout", "commerce", "live", 0, ["personal"], [], ["web"],
     "Paying for marketplace products. Needs the Digital Marketplace feature too.",
     "Off in the iOS/Android apps until Apple App Store and Google Play rules for digital goods have been "
     "reviewed; web checkout only."),
    ("marketplace.selling", "Sell on the marketplace", "commerce", "coming_soon", 0, ["business"], [], [],
     "Merchants list digital products and subscription plans.", "Each seller still needs approval by an admin."),
    ("subscriptions", "My Subscriptions", "commerce", "coming_soon", 0, ["personal"], [], [],
     "Customers subscribe to merchants' plans; renewals are paid from their wallet.", None),
    ("subscriptions.card_payments", "Pay subscriptions by card", "cards", "disabled", 0, ["personal"], [], [],
     "Recurring card-not-present charges on the BukkaPay card.",
     "Rain must confirm in writing that the BukkaPay card programme supports recurring card-not-present payments "
     "for these merchant categories."),
    ("global_payments", "Global Payments", "payments", "live", 2, ["personal"], [], [],
     "Cross-border payments on approved corridors only (Admin → Corridors).", None),
    ("merchant.global_payouts", "Global payouts", "payments", "coming_soon", 0, ["business"], [], [],
     "Merchants pay out their balance to approved beneficiaries in other currencies.",
     "Needs live payout rails for the destination countries."),
    ("developer_api", "Developer API", "developers", "live", 0, ["business"], [], [],
     "API keys, webhooks, checkout and subscription sessions.", None),
    ("provider.zimbabwe_psp", "Zimbabwe local on/off-ramp", "providers", "disabled", 0, [], ["ZW"], [],
     "Local USD / ZiG deposits and withdrawals through the Zimbabwe PSP.",
     "Provider not selected yet: needs the contract, API documentation and sandbox credentials "
     "(docs/ecosystem/zimbabwe-psp-onboarding.md)."),
]


def upgrade() -> None:
    table = op.create_table(
        "feature_flags",
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("min_kyc_level", sa.Integer(), nullable=False),
        sa.Column("account_types", postgresql.JSONB(), nullable=False),
        sa.Column("countries", postgresql.JSONB(), nullable=False),
        sa.Column("currencies", postgresql.JSONB(), nullable=False),
        sa.Column("platforms", postgresql.JSONB(), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("dependency_note", sa.Text(), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('live','coming_soon','maintenance','disabled')", name="ck_feature_flags_status"),
        sa.CheckConstraint("min_kyc_level BETWEEN 0 AND 3", name="ck_feature_flags_kyc"),
    )
    op.bulk_insert(table, [
        {"key": k, "title": t, "category": c, "status": s, "min_kyc_level": kyc, "account_types": acct,
         "countries": countries, "currencies": [], "platforms": platforms, "description": d, "dependency_note": dep}
        for k, t, c, s, kyc, acct, countries, platforms, d, dep in SEED
    ])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("feature_flags")
