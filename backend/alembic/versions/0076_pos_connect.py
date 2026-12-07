"""BukkaPay POS Connect (merchant-presented dynamic QR at retail checkouts): pos_integrations, pos_stores,
pos_terminals, pos_payment_sessions, pos_refunds. Money stays on the existing ledger (journal entries). Additive; RLS on.

Revision ID: 0076_pos_connect
Revises: 0075_trade_compliance
Create Date: 2026-12-07
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls
from app.models.pos import SESSION_STATUSES

revision: str = '0076_pos_connect'
down_revision: Union[str, None] = '0075_trade_compliance'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
GEN = sa.text("gen_random_uuid()")
NOW = sa.text("now()")
MONEY = sa.Numeric(18, 2)


def upgrade() -> None:
    op.create_table(
        "pos_integrations",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False, unique=True),
        sa.Column("status", sa.String(18), nullable=False),
        sa.Column("adapter", sa.String(20), nullable=False),
        sa.Column("pos_vendor", sa.Text(), nullable=True),
        sa.Column("allowed_currencies", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("per_payment_limit", MONEY, nullable=True),
        sa.Column("daily_limit", MONEY, nullable=True),
        sa.Column("qr_ttl_seconds", sa.Integer(), nullable=False),
        sa.Column("applied_by", UUID, nullable=True),
        sa.Column("approved_by", sa.String(80), nullable=True),
        sa.Column("approved_at", TS, nullable=True),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("status IN ('pending_approval','active','suspended','rejected')", name="ck_pos_int_status"),
        sa.CheckConstraint("qr_ttl_seconds BETWEEN 30 AND 900", name="ck_pos_int_ttl"),
    )
    op.create_table(
        "pos_stores",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("country", sa.String(2), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.UniqueConstraint("merchant_id", "code", name="uq_pos_stores_code"),
        sa.CheckConstraint("status IN ('active','suspended','closed')", name="ck_pos_stores_status"),
    )
    op.create_index("ix_pos_stores_merchant_id", "pos_stores", ["merchant_id"])
    op.create_table(
        "pos_terminals",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False),
        sa.Column("store_id", UUID, sa.ForeignKey("pos_stores.id"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("last_seen_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.UniqueConstraint("store_id", "code", name="uq_pos_terminals_code"),
        sa.CheckConstraint("status IN ('active','suspended','retired')", name="ck_pos_terminals_status"),
    )
    op.create_index("ix_pos_terminals_merchant_id", "pos_terminals", ["merchant_id"])
    op.create_index("ix_pos_terminals_store_id", "pos_terminals", ["store_id"])
    op.create_table(
        "pos_payment_sessions",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(40), nullable=False, unique=True),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False),
        sa.Column("store_id", UUID, sa.ForeignKey("pos_stores.id"), nullable=False),
        sa.Column("terminal_id", UUID, sa.ForeignKey("pos_terminals.id"), nullable=False),
        sa.Column("mode", sa.String(4), nullable=False),
        sa.Column("merchant_reference", sa.String(80), nullable=False),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("basket_reference", sa.String(80), nullable=True),
        sa.Column("pos_timestamp", TS, nullable=True),
        sa.Column("status", sa.String(18), nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("opened_at", TS, nullable=True),
        sa.Column("payer_user_id", UUID, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("payer_card_id", UUID, sa.ForeignKey("wallet_cards.id"), nullable=True),
        sa.Column("debit_currency", sa.String(3), nullable=True),
        sa.Column("debit_amount", MONEY, nullable=True),
        sa.Column("fx_rate", sa.Numeric(20, 10), nullable=True),
        sa.Column("customer_fee", MONEY, nullable=False),
        sa.Column("merchant_fee", MONEY, nullable=False),
        sa.Column("net_to_merchant", MONEY, nullable=True),
        sa.Column("journal_entry_id", UUID, sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("refunded_amount", MONEY, nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("paid_at", TS, nullable=True),
        sa.Column("cancelled_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.UniqueConstraint("merchant_id", "idempotency_key", name="uq_pos_sessions_idempotency"),
        sa.CheckConstraint("status IN (" + ",".join(f"'{s}'" for s in SESSION_STATUSES) + ")", name="ck_pos_sessions_status"),
        sa.CheckConstraint("mode IN ('live','test')", name="ck_pos_sessions_mode"),
        sa.CheckConstraint("amount > 0", name="ck_pos_sessions_amount"),
        sa.CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount", name="ck_pos_sessions_refunded"),
    )
    op.create_index("ix_pos_sessions_merchant", "pos_payment_sessions", ["merchant_id", "created_at"])
    op.create_index("ix_pos_sessions_expiry", "pos_payment_sessions", ["status", "expires_at"])
    op.create_index("ix_pos_sessions_payer", "pos_payment_sessions", ["payer_user_id", "created_at"])
    op.create_table(
        "pos_refunds",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(40), nullable=False, unique=True),
        sa.Column("session_id", UUID, sa.ForeignKey("pos_payment_sessions.id"), nullable=False),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("journal_entry_id", UUID, sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("requested_by", sa.String(80), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.UniqueConstraint("merchant_id", "idempotency_key", name="uq_pos_refunds_idempotency"),
        sa.CheckConstraint("status IN ('successful','failed')", name="ck_pos_refunds_status"),
        sa.CheckConstraint("amount > 0", name="ck_pos_refunds_amount"),
    )
    op.create_index("ix_pos_refunds_session_id", "pos_refunds", ["session_id"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for t in ("pos_refunds", "pos_payment_sessions", "pos_terminals", "pos_stores", "pos_integrations"):
        op.drop_table(t)
