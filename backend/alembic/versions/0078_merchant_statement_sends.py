"""merchant_statement_sends: BukkaPay invoices and fee statements emailed to businesses (each once). Additive; RLS on.

Revision ID: 0078_merchant_statement_sends
Revises: 0077_bank_rail
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0078_merchant_statement_sends'
down_revision: Union[str, None] = '0077_bank_rail'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "merchant_statement_sends",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("merchant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("merchants.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("number", sa.String(60), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("merchant_id", "number", name="uq_merchant_statement_send"),
    )
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("merchant_statement_sends")
