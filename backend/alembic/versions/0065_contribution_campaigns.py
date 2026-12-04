"""Contribution campaigns paid through a payment link straight into the organiser's wallet: campaign columns on
contribution_groups, method/fee/net on contributions, and the owner's default contribution fee (3%, kept from each
contribution) as a fee rule only if none exists. Additive.

Revision ID: 0065_contribution_campaigns
Revises: 0064_biometric_devices
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0065_contribution_campaigns'
down_revision: Union[str, None] = '0064_biometric_devices'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("contribution_groups", sa.Column("payment_link_id", postgresql.UUID(as_uuid=True),
                                                   sa.ForeignKey("payment_links.id", ondelete="SET NULL"), nullable=True))
    op.create_unique_constraint("contribution_groups_payment_link_id_key", "contribution_groups", ["payment_link_id"])
    op.add_column("contribution_groups", sa.Column("campaign_type", sa.String(20), nullable=True))
    op.add_column("contribution_groups", sa.Column("beneficiary_note", sa.Text(), nullable=True))
    op.add_column("contribution_groups", sa.Column("show_total", sa.Boolean(), nullable=False, server_default="true"))
    op.add_column("contribution_groups", sa.Column("suspended_at", TS, nullable=True))
    op.add_column("contribution_groups", sa.Column("suspended_reason", sa.Text(), nullable=True))
    op.add_column("contributions", sa.Column("method", sa.String(10), nullable=True))
    op.add_column("contributions", sa.Column("fee", sa.Numeric(14, 2), nullable=True))
    op.add_column("contributions", sa.Column("net", sa.Numeric(14, 2), nullable=True))
    op.add_column("contributions", sa.Column("reference", sa.Text(), nullable=True))
    op.execute(sa.text(
        "INSERT INTO fee_schedules (id, product, percentage, fixed, priority, active, created_at, updated_at) "
        "SELECT gen_random_uuid(), 'contribution', CAST('3.0000' AS numeric), 0, 0, true, now(), now() "
        "WHERE NOT EXISTS (SELECT 1 FROM fee_schedules WHERE product = 'contribution' AND active)"))
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for col in ("reference", "net", "fee", "method"):
        op.drop_column("contributions", col)
    for col in ("suspended_reason", "suspended_at", "show_total", "beneficiary_note", "campaign_type"):
        op.drop_column("contribution_groups", col)
    op.drop_constraint("contribution_groups_payment_link_id_key", "contribution_groups", type_="unique")
    op.drop_column("contribution_groups", "payment_link_id")
