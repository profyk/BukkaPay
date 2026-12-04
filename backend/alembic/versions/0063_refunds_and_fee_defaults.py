"""Marketplace partial refunds (marketplace_orders.refunded_amount) and customer refund requests; the owner's
default marketplace fees (7% on one-time sales, 5% on subscription payments, paid by the merchant out of the sale)
as ordinary fee rules — only if no active rule for the product exists, so an admin's own rule always wins.
Additive; RLS on.

Revision ID: 0063_refunds_and_fee_defaults
Revises: 0062_developer_platform
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0063_refunds_and_fee_defaults'
down_revision: Union[str, None] = '0062_developer_platform'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
DEFAULT_FEES = (("marketplace_sale", "7.0000"), ("subscription_charge", "5.0000"))


def upgrade() -> None:
    op.add_column("marketplace_orders", sa.Column("refunded_amount", sa.Numeric(14, 2), nullable=False,
                                                  server_default="0"))
    op.create_check_constraint("ck_marketplace_orders_refunded", "marketplace_orders",
                               "refunded_amount >= 0 AND refunded_amount <= amount")
    op.execute("UPDATE marketplace_orders SET refunded_amount = amount WHERE status = 'refunded'")
    op.create_table(
        "marketplace_refund_requests",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("order_id", UUID, sa.ForeignKey("marketplace_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("customer_id", UUID, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False), sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False), sa.Column("within_policy", sa.Boolean(), nullable=False),
        sa.Column("response", sa.Text(), nullable=True), sa.Column("decided_at", TS, nullable=True),
        sa.Column("decided_by", sa.String(60), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('open','approved','declined','escalated','cancelled')",
                           name="ck_marketplace_refund_requests_status"),
        sa.CheckConstraint("amount > 0", name="ck_marketplace_refund_requests_amount"),
    )
    op.create_index("ix_marketplace_refund_requests_order_id", "marketplace_refund_requests", ["order_id"])
    op.create_index("ix_marketplace_refund_requests_merchant_id", "marketplace_refund_requests", ["merchant_id"])
    op.create_index("uq_marketplace_refund_requests_open", "marketplace_refund_requests", ["order_id"], unique=True,
                    postgresql_where=sa.text("status IN ('open','escalated')"))
    for product, pct in DEFAULT_FEES:
        op.execute(sa.text(
            "INSERT INTO fee_schedules (id, product, percentage, fixed, priority, active, created_at, updated_at) "
            "SELECT gen_random_uuid(), :p, CAST(:pct AS numeric), 0, 0, true, now(), now() "
            "WHERE NOT EXISTS (SELECT 1 FROM fee_schedules WHERE product = :p AND active)"
        ).bindparams(p=product, pct=pct))
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("marketplace_refund_requests")
    op.drop_constraint("ck_marketplace_orders_refunded", "marketplace_orders", type_="check")
    op.drop_column("marketplace_orders", "refunded_amount")
    # Fee rules are business data: kept (an admin can retire them).
