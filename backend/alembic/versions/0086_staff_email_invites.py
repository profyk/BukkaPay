"""Merchant staff email invites: email, one-time token hash, expiry, send tracking. Additive.

Revision ID: 0086_staff_email_invites
Revises: 0085_feed_indexes
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0086_staff_email_invites'
down_revision: Union[str, None] = '0085_feed_indexes'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMNS = (("email", "VARCHAR(254)"), ("invite_token_hash", "VARCHAR(64)"), ("invite_expires_at", "TIMESTAMPTZ"),
           ("invite_sent_at", "TIMESTAMPTZ"), ("invite_send_count", "INTEGER NOT NULL DEFAULT 0"),
           ("invited_by", "UUID"))


def upgrade() -> None:
    for col, ddl in COLUMNS:
        op.execute(f"ALTER TABLE merchant_staff ADD COLUMN IF NOT EXISTS {col} {ddl}")
    op.execute("CREATE INDEX IF NOT EXISTS ix_merchant_staff_email ON merchant_staff (email)")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_merchant_staff_invite_token_hash ON merchant_staff (invite_token_hash)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_merchant_staff_invite_token_hash")
    op.execute("DROP INDEX IF EXISTS ix_merchant_staff_email")
    for col, _ in reversed(COLUMNS):
        op.execute(f"ALTER TABLE merchant_staff DROP COLUMN IF EXISTS {col}")
