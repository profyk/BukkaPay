"""Speed: indexes matching the busiest "newest first" lookups — a customer's activity feed, their notifications,
a business's payments, and the Security Centre timeline. Built CONCURRENTLY so production keeps writing.

Revision ID: 0085_feed_indexes
Revises: 0084_security_centre
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0085_feed_indexes'
down_revision: Union[str, None] = '0084_security_centre'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = (
    ("ix_transactions_user_created", "transactions (user_id, created_at DESC)"),
    ("ix_notifications_user_created", "notifications (user_id, created_at DESC)"),
    ("ix_merchant_transactions_merchant_created", "merchant_transactions (merchant_id, created_at DESC)"),
    ("ix_security_events_created_at", "security_events (created_at)"),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, target in INDEXES:
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {target}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _ in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
