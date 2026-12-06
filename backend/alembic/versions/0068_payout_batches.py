"""Bulk payouts: payout_batches and payout_batch_items (each valid row becomes an ordinary merchant payout).
Additive; RLS on.

Revision ID: 0068_payout_batches
Revises: 0067_fk_lookup_indexes
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0068_payout_batches'
down_revision: Union[str, None] = '0067_fk_lookup_indexes'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "payout_batches",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_by", UUID, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("source_currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("valid_count", sa.Integer(), nullable=False),
        sa.Column("total_send", sa.BigInteger(), nullable=False),
        sa.Column("total_fee", sa.BigInteger(), nullable=False),
        sa.Column("submitted_at", TS, nullable=True),
        sa.Column("approved_by", UUID, nullable=True),
        sa.Column("approved_at", TS, nullable=True),
        sa.Column("completed_at", TS, nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('draft','pending_approval','processing','completed','cancelled','rejected')",
                           name="ck_payout_batches_status"),
        sa.CheckConstraint("item_count >= 0 AND valid_count >= 0 AND total_send >= 0 AND total_fee >= 0",
                           name="ck_payout_batches_totals"),
    )
    op.create_index("ix_payout_batches_merchant", "payout_batches", ["merchant_id", "created_at"])
    op.create_table(
        "payout_batch_items",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("batch_id", UUID, sa.ForeignKey("payout_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("recipient_id", UUID, sa.ForeignKey("payout_recipients.id"), nullable=True),
        sa.Column("payout_id", UUID, sa.ForeignKey("payouts.id"), nullable=True, unique=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("status IN ('valid','invalid','created','failed','skipped')",
                           name="ck_payout_batch_items_status"),
        sa.CheckConstraint("amount >= 0", name="ck_payout_batch_items_amount"),
    )
    op.create_index("uq_payout_batch_items_line", "payout_batch_items", ["batch_id", "line_no"], unique=True)
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("payout_batch_items")
    op.drop_table("payout_batches")
