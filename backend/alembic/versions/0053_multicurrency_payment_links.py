"""Multi-currency payment links: payer country / receive currency, and hosted
card checkouts. Additive.

Revision ID: 0053_multicurrency_payment_links
Revises: 0052_ledger_seal
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

from app.db import rls

revision: str = '0053_multicurrency_payment_links'
down_revision: Union[str, None] = '0052_ledger_seal'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("payment_links", sa.Column("payer_country", sa.String(2), nullable=True))
    op.add_column("payment_links", sa.Column("receive_currency", sa.String(3), nullable=True))
    op.create_table(
        "link_checkouts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("payment_link_id", UUID(as_uuid=True), sa.ForeignKey("payment_links.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("reference", sa.String(40), nullable=False, unique=True),
        sa.Column("amount", sa.Numeric(20, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("provider_reference", sa.String(120), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("payer_name", sa.Text(), nullable=True),
        sa.Column("payer_email", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_link_checkouts_amount_positive"),
        sa.CheckConstraint("status IN ('pending','completed','failed','expired')", name="ck_link_checkouts_status"),
    )
    op.create_index("ix_link_checkouts_payment_link_id", "link_checkouts", ["payment_link_id"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_index("ix_link_checkouts_payment_link_id", table_name="link_checkouts")
    op.drop_table("link_checkouts")
    op.drop_column("payment_links", "receive_currency")
    op.drop_column("payment_links", "payer_country")
