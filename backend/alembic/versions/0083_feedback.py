"""Customer & merchant feedback: app ratings, NPS, ideas, bugs, complaints (+ when we last asked). Additive.

Revision ID: 0083_feedback
Revises: 0082_autopay_engine
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

from app.db import rls

revision: str = '0083_feedback'
down_revision: Union[str, None] = '0082_autopay_engine'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS feedback (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID REFERENCES users(id) ON DELETE SET NULL,
            merchant_id UUID REFERENCES merchants(id) ON DELETE SET NULL,
            source VARCHAR(14) NOT NULL,
            kind VARCHAR(10) NOT NULL,
            rating INTEGER, nps INTEGER, message TEXT,
            context JSONB NOT NULL DEFAULT '{}'::jsonb,
            status VARCHAR(10) NOT NULL DEFAULT 'new',
            tags JSONB NOT NULL DEFAULT '[]'::jsonb,
            admin_note TEXT, reply TEXT, handled_by TEXT, handled_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_feedback_kind CHECK (kind IN ('rating','nps','idea','bug','praise','complaint')),
            CONSTRAINT ck_feedback_status CHECK (status IN ('new','triaged','planned','done','wont_fix')),
            CONSTRAINT ck_feedback_rating CHECK (rating IS NULL OR rating BETWEEN 1 AND 5),
            CONSTRAINT ck_feedback_nps CHECK (nps IS NULL OR nps BETWEEN 0 AND 10),
            CONSTRAINT ck_feedback_source CHECK (source IN ('customer_app','merchant_web','pos_portal','pay_page'))
        )""")
    for col in ("user_id", "merchant_id", "kind", "status"):
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_feedback_{col} ON feedback ({col})")
    op.execute("""
        CREATE TABLE IF NOT EXISTS feedback_prompt_state (
            user_id UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            last_prompted_at TIMESTAMPTZ, last_answered_at TIMESTAMPTZ, dismissals INTEGER NOT NULL DEFAULT 0
        )""")
    op.execute(rls.ENABLE)  # deny-by-default for Supabase's API roles (no client reads these directly)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS feedback_prompt_state")
    op.execute("DROP TABLE IF EXISTS feedback")
