"""Autopays become real scheduled payments: payee (BukkaPay customer, business, or reminder-only), source wallet, PIN
consent, start/end, runs with one row per due date (idempotent), retries on insufficient funds. Existing autopays become
reminder-only (they never moved money). Additive.

Revision ID: 0082_autopay_engine
Revises: 0081_escrow_fairness
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

from app.db import rls

revision: str = '0082_autopay_engine'
down_revision: Union[str, None] = '0081_escrow_fairness'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = (
    ("payee_type", "VARCHAR(10) NOT NULL DEFAULT 'reminder'"),
    ("payee_user_id", "UUID REFERENCES users(id) ON DELETE RESTRICT"),
    ("payee_merchant_id", "UUID REFERENCES merchants(id) ON DELETE RESTRICT"),
    ("payee_label", "TEXT"),
    ("source_card_id", "UUID REFERENCES wallet_cards(id) ON DELETE RESTRICT"),
    ("currency", "VARCHAR(3)"),
    ("status", "VARCHAR(10) NOT NULL DEFAULT 'active'"),
    ("start_date", "DATE"),
    ("end_date", "DATE"),
    ("max_payments", "INTEGER"),
    ("payments_made", "INTEGER NOT NULL DEFAULT 0"),
    ("periods_elapsed", "INTEGER NOT NULL DEFAULT 0"),
    ("remind_days_before", "INTEGER NOT NULL DEFAULT 1"),
    ("last_reminded_for", "DATE"),
    ("consent_at", "TIMESTAMPTZ"),
    ("paused_reason", "TEXT"),
)


def upgrade() -> None:
    for col, ddl in COLUMNS:
        op.execute(f"ALTER TABLE auto_pays ADD COLUMN IF NOT EXISTS {col} {ddl}")
    op.execute("UPDATE auto_pays SET status = CASE WHEN is_active THEN 'active' ELSE 'paused' END, "
               "start_date = coalesce(start_date, (next_payment_date AT TIME ZONE 'UTC')::date)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_auto_pays_status ON auto_pays (status)")
    op.execute("ALTER TABLE auto_pays DROP CONSTRAINT IF EXISTS ck_auto_pays_engine")
    op.execute("ALTER TABLE auto_pays ADD CONSTRAINT ck_auto_pays_engine CHECK ("
               "payee_type IN ('wallet','merchant','reminder') AND status IN ('active','paused','cancelled','ended') "
               "AND (payee_type <> 'wallet' OR payee_user_id IS NOT NULL) "
               "AND (payee_type <> 'merchant' OR payee_merchant_id IS NOT NULL) "
               "AND (payee_type = 'reminder' OR (source_card_id IS NOT NULL AND consent_at IS NOT NULL)) "
               "AND remind_days_before BETWEEN 0 AND 14)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS auto_pay_runs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            autopay_id UUID NOT NULL REFERENCES auto_pays(id) ON DELETE CASCADE,
            due_date DATE NOT NULL,
            status VARCHAR(10) NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TIMESTAMPTZ,
            amount NUMERIC(14,2) NOT NULL,
            reference TEXT,
            error TEXT,
            paid_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_auto_pay_runs_due UNIQUE (autopay_id, due_date),
            CONSTRAINT ck_auto_pay_runs_status CHECK (status IN ('pending','paid','retrying','failed','skipped','reminded'))
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_auto_pay_runs_autopay_id ON auto_pay_runs (autopay_id)")
    op.execute(rls.ENABLE)  # deny-by-default for Supabase's API roles (no client reads these directly)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS auto_pay_runs")
    op.execute("ALTER TABLE auto_pays DROP CONSTRAINT IF EXISTS ck_auto_pays_engine")
    op.execute("DROP INDEX IF EXISTS ix_auto_pays_status")
    for col, _ in reversed(COLUMNS):
        op.execute(f"ALTER TABLE auto_pays DROP COLUMN IF EXISTS {col}")
