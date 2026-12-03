"""Merchant global payouts on the existing payout engine: payouts and payout_recipients gain a nullable
merchant_id; a merchant payout has no source wallet (it comes from the merchant's ledger account); new statuses
pending_approval / under_review / rejected (status widened to 20 chars); approval and review columns.
Additive and reversible: existing customer payouts are untouched.

Revision ID: 0061_merchant_global_payouts
Revises: 0060_marketplace_subscriptions
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0061_merchant_global_payouts'
down_revision: Union[str, None] = '0060_marketplace_subscriptions'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
NEW = ("status IN ('quoted','pending_approval','confirmed','under_review','submitted','processing','paid',"
       "'failed','returned','reversed','expired','cancelled','rejected')")
OLD = ("status IN ('quoted','confirmed','submitted','processing','paid','failed','returned','reversed',"
       "'expired','cancelled')")


def upgrade() -> None:
    op.alter_column("payouts", "status", type_=sa.String(20), existing_type=sa.String(12), existing_nullable=False)
    op.drop_constraint("ck_payouts_status", "payouts", type_="check")
    op.create_check_constraint("ck_payouts_status", "payouts", NEW)
    op.alter_column("payouts", "source_wallet_id", nullable=True, existing_type=UUID)
    op.add_column("payouts", sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="RESTRICT"),
                                       nullable=True))
    op.create_index("ix_payouts_merchant_id", "payouts", ["merchant_id"])
    for name, type_ in (("approved_by", UUID), ("approved_at", sa.DateTime(timezone=True)),
                        ("reviewed_by", UUID), ("reviewed_at", sa.DateTime(timezone=True)), ("review_note", sa.Text())):
        op.add_column("payouts", sa.Column(name, type_, nullable=True))
    # A payout either comes from a customer wallet or from a merchant balance.
    op.create_check_constraint("ck_payouts_source", "payouts",
                               "(source_wallet_id IS NOT NULL) <> (merchant_id IS NOT NULL)")
    op.add_column("payout_recipients", sa.Column("merchant_id", UUID,
                                                 sa.ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=True))
    op.create_index("ix_payout_recipients_merchant_id", "payout_recipients", ["merchant_id"])


def downgrade() -> None:
    op.drop_index("ix_payout_recipients_merchant_id", table_name="payout_recipients")
    op.drop_column("payout_recipients", "merchant_id")
    op.drop_constraint("ck_payouts_source", "payouts", type_="check")
    for name in ("review_note", "reviewed_at", "reviewed_by", "approved_at", "approved_by"):
        op.drop_column("payouts", name)
    op.drop_index("ix_payouts_merchant_id", table_name="payouts")
    op.drop_column("payouts", "merchant_id")
    op.alter_column("payouts", "source_wallet_id", nullable=False, existing_type=UUID)
    op.drop_constraint("ck_payouts_status", "payouts", type_="check")
    op.create_check_constraint("ck_payouts_status", "payouts", OLD)
    op.alter_column("payouts", "status", type_=sa.String(12), existing_type=sa.String(20), existing_nullable=False)
