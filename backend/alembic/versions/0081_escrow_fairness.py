"""Escrow fairness for sellers: part payments, split resolutions, delivery proof (72-hour buyer response window),
evidence and claimed refunds. Additive; idempotent because 0030 builds the escrow tables from the current models.

Revision ID: 0081_escrow_fairness
Revises: 0080_merchant_branding
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0081_escrow_fairness'
down_revision: Union[str, None] = '0080_merchant_branding'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATUSES = "('funded','released','refunded','disputed','resolved')"
EVENTS = ("('funded','buyer_confirmed','delivery_verified','released','disputed','resolved_release',"
          "'resolved_refund','refunded','auto_released','shipped','delivered','evidence','part_released',"
          "'resolved_split')")


def upgrade() -> None:
    for col, ddl in (("released_amount", "NUMERIC(20,2) NOT NULL DEFAULT 0"),
                     ("refunded_amount", "NUMERIC(20,2) NOT NULL DEFAULT 0"),
                     ("fee_charged", "NUMERIC(20,2) NOT NULL DEFAULT 0"),
                     ("shipped_at", "TIMESTAMPTZ"), ("delivered_at", "TIMESTAMPTZ"),
                     ("delivery_proof", "JSONB NOT NULL DEFAULT '{}'::jsonb"),
                     ("claimed_refund", "NUMERIC(20,2)")):
        op.execute(f"ALTER TABLE escrow_contracts ADD COLUMN IF NOT EXISTS {col} {ddl}")
    # Escrows settled before this change were paid or refunded in full.
    op.execute("UPDATE escrow_contracts SET released_amount = amount, fee_charged = fee_amount "
               "WHERE status = 'released' AND released_amount = 0")
    op.execute("UPDATE escrow_contracts SET refunded_amount = amount WHERE status = 'refunded' AND refunded_amount = 0")
    op.execute("ALTER TABLE escrow_contracts DROP CONSTRAINT IF EXISTS ck_escrow_contracts_status")
    op.execute(f"ALTER TABLE escrow_contracts ADD CONSTRAINT ck_escrow_contracts_status CHECK (status IN {STATUSES})")
    op.execute("ALTER TABLE escrow_contracts DROP CONSTRAINT IF EXISTS ck_escrow_contracts_parts")
    op.execute("ALTER TABLE escrow_contracts ADD CONSTRAINT ck_escrow_contracts_parts CHECK (released_amount >= 0 "
               "AND refunded_amount >= 0 AND released_amount + refunded_amount <= amount "
               "AND fee_charged >= 0 AND fee_charged <= fee_amount)")
    op.execute("ALTER TABLE escrow_events DROP CONSTRAINT IF EXISTS ck_escrow_events_event")
    op.execute(f"ALTER TABLE escrow_events ADD CONSTRAINT ck_escrow_events_event CHECK (event IN {EVENTS})")


def downgrade() -> None:
    op.execute("ALTER TABLE escrow_contracts DROP CONSTRAINT IF EXISTS ck_escrow_contracts_parts")
    for col in ("claimed_refund", "delivery_proof", "delivered_at", "shipped_at", "fee_charged", "refunded_amount",
                "released_amount"):
        op.execute(f"ALTER TABLE escrow_contracts DROP COLUMN IF EXISTS {col}")
