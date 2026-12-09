"""Security Centre: security_events (append-only log), ip_blocks (automatic + manual), the Security Officer admin
role. Additive.

Revision ID: 0084_security_centre
Revises: 0083_feedback
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

from app.db import rls

revision: str = '0084_security_centre'
down_revision: Union[str, None] = '0083_feedback'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE admin_role ADD VALUE IF NOT EXISTS 'security_officer'")
    op.execute("""
        CREATE TABLE IF NOT EXISTS security_events (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            kind VARCHAR(32) NOT NULL,
            severity VARCHAR(8) NOT NULL DEFAULT 'low',
            ip VARCHAR(45), user_id UUID, method VARCHAR(8), path TEXT, status INTEGER, user_agent TEXT,
            detail JSONB NOT NULL DEFAULT '{}'::jsonb
        )""")
    for col in ("kind", "ip", "user_id", "created_at"):
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_security_events_{col} ON security_events ({col})")
    # Append-only, like the other audit trails.
    op.execute("""
        CREATE OR REPLACE FUNCTION security_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'security_events is append-only'; END $$""")
    op.execute("DROP TRIGGER IF EXISTS trg_security_events_append_only ON security_events")
    op.execute("CREATE TRIGGER trg_security_events_append_only BEFORE UPDATE OR DELETE ON security_events "
               "FOR EACH ROW EXECUTE FUNCTION security_events_append_only()")
    op.execute("""
        CREATE TABLE IF NOT EXISTS ip_blocks (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            cidr VARCHAR(49) NOT NULL,
            source VARCHAR(6) NOT NULL CHECK (source IN ('auto','manual')),
            reason TEXT NOT NULL,
            expires_at TIMESTAMPTZ, created_by TEXT, lifted_at TIMESTAMPTZ, lifted_by TEXT
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ip_blocks_cidr ON ip_blocks (cidr)")
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ip_blocks")
    op.execute("DROP TABLE IF EXISTS security_events")
    op.execute("DROP FUNCTION IF EXISTS security_events_append_only()")
