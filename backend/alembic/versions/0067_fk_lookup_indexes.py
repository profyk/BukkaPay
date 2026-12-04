"""Indexes on foreign keys used for lookups (QA audit): wallet transfers, card holds, payouts, top-ups,
withdrawals, marketplace orders, card disputes. Additive; IF NOT EXISTS so a re-run is harmless.

Revision ID: 0067_fk_lookup_indexes
Revises: 0066_paynow_provider
Create Date: 2026-12-05
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0067_fk_lookup_indexes'
down_revision: Union[str, None] = '0066_paynow_provider'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEXES = [
    ("ix_transfers_sender_card_id", "transfers", "sender_card_id"),
    ("ix_transfers_recipient_card_id", "transfers", "recipient_card_id"),
    ("ix_card_authorizations_wallet_card_id", "card_authorizations", "wallet_card_id"),
    ("ix_card_disputes_user_id", "card_disputes", "user_id"),
    ("ix_payouts_source_wallet_id", "payouts", "source_wallet_id"),
    ("ix_payouts_recipient_id", "payouts", "recipient_id"),
    ("ix_withdrawal_requests_wallet_card_id", "withdrawal_requests", "wallet_card_id"),
    ("ix_funding_requests_wallet_card_id", "funding_requests", "wallet_card_id"),
    ("ix_marketplace_orders_wallet_id", "marketplace_orders", "wallet_id"),
    ("ix_marketplace_orders_product_id", "marketplace_orders", "product_id"),
]


def upgrade() -> None:
    for name, table, column in INDEXES:
        op.execute(f'CREATE INDEX IF NOT EXISTS {name} ON {table} ({column})')


def downgrade() -> None:
    for name, _, _ in INDEXES:
        op.execute(f'DROP INDEX IF EXISTS {name}')
