"""Smart dual-wallet card routing (LB/IB split funding with auto-FX) and the
Rain collateral rebalance log. Additive: existing authorizations keep
routing = NULL and settle exactly as before.

Revision ID: 0051_smart_card_routing_treasury
Revises: 0050_yellowcard_and_pricing
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

from app.db import rls

revision: str = '0051_smart_card_routing_treasury'
down_revision: Union[str, None] = '0050_yellowcard_and_pricing'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

AMOUNT = sa.Numeric(20, 2)
MONEY6 = sa.Numeric(18, 6)


def upgrade() -> None:
    def add(name, *args, **kw):
        op.add_column("card_authorizations", sa.Column(name, *args, **kw))

    add("routing", sa.String(12), nullable=True)
    add("primary_billing_amount", AMOUNT, nullable=True)
    add("secondary_wallet_card_id", UUID(as_uuid=True),
        sa.ForeignKey("wallet_cards.id", ondelete="RESTRICT"), nullable=True)
    add("secondary_wallet_currency", sa.String(3), nullable=True)
    add("secondary_wallet_amount", AMOUNT, nullable=True)
    add("secondary_held_amount", AMOUNT, nullable=False, server_default=sa.text("0"))
    add("secondary_billing_amount", AMOUNT, nullable=True)
    add("secondary_fx_rate", sa.Numeric(18, 8), nullable=True)
    add("secondary_fx_spread", AMOUNT, nullable=True)
    add("secondary_fx_buffer", AMOUNT, nullable=True)
    op.create_index("ix_card_auth_secondary_wallet", "card_authorizations", ["secondary_wallet_card_id"],
                    postgresql_where=sa.text("secondary_wallet_card_id IS NOT NULL"))

    op.create_table(
        "treasury_rebalance_logs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("trigger", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("usd_liabilities", MONEY6, nullable=False),
        sa.Column("target_collateral", MONEY6, nullable=False),
        sa.Column("rain_balance", MONEY6, nullable=False),
        sa.Column("yellowcard_usd_balance", MONEY6, nullable=False),
        sa.Column("collateral_ratio", sa.Numeric(10, 4), nullable=False),
        sa.Column("amount", MONEY6, nullable=False, server_default=sa.text("0")),
        sa.Column("balance_source", sa.String(20), nullable=False),
        sa.Column("provider_reference", sa.String(120), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("actor_id", UUID(as_uuid=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('ok','skipped','pending','submitted','completed','failed','alert')",
                           name="ck_treasury_rebalance_status"),
    )
    op.create_index("ix_treasury_rebalance_created", "treasury_rebalance_logs", ["created_at"])
    # Deny-all to Supabase's anon/authenticated roles: only the API (service role) reads or writes.
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_index("ix_treasury_rebalance_created", table_name="treasury_rebalance_logs")
    op.drop_table("treasury_rebalance_logs")
    op.drop_index("ix_card_auth_secondary_wallet", table_name="card_authorizations")
    for c in ("secondary_fx_buffer", "secondary_fx_spread", "secondary_fx_rate", "secondary_billing_amount",
              "secondary_held_amount", "secondary_wallet_amount", "secondary_wallet_currency",
              "secondary_wallet_card_id", "primary_billing_amount", "routing"):
        op.drop_column("card_authorizations", c)
