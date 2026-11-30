"""Dual wallets (USD core + local sub-wallet) and rail details for Yellow Card,
Zimbabwe mobile money and Rain. Additive and safe on existing data:

- wallet_cards.wallet_type: each customer's earliest default/oldest wallet per
  currency becomes core_usd (USD) or local_sub (any other currency); any other
  wallet in the same currency stays `extra`, so existing duplicates never
  break the new uniqueness rule (which only covers core_usd/local_sub).
- funding/withdrawal requests gain nullable rail columns.

Missing USD core / local wallets are created lazily (app.wallets.provisioning)
the next time a customer uses the app, not here.

Revision ID: 0049_dual_wallets_and_rails
Revises: 0048_world_countries
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0049_dual_wallets_and_rails'
down_revision: Union[str, None] = '0048_world_countries'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('wallet_cards', sa.Column('wallet_type', sa.String(12), nullable=False, server_default='extra'))
    op.create_check_constraint('ck_wallet_cards_wallet_type', 'wallet_cards',
                               "wallet_type IN ('core_usd','local_sub','extra')")
    # One primary wallet per (customer, currency): the default one if any, else the oldest.
    op.execute("""
        UPDATE wallet_cards w SET wallet_type = CASE WHEN w.currency = 'USD' THEN 'core_usd' ELSE 'local_sub' END
        FROM (
            SELECT DISTINCT ON (user_id, currency) id
            FROM wallet_cards
            ORDER BY user_id, currency, is_default DESC, created_at ASC, id ASC
        ) first
        WHERE w.id = first.id
    """)
    op.create_index('uq_wallet_cards_user_currency_primary', 'wallet_cards', ['user_id', 'currency'], unique=True,
                    postgresql_where=sa.text("wallet_type IN ('core_usd','local_sub')"))

    op.add_column('funding_requests', sa.Column('channel', sa.String(20), nullable=True))
    op.add_column('funding_requests', sa.Column('credit_currency', sa.String(3), nullable=True))
    op.add_column('funding_requests', sa.Column('credit_amount', sa.Numeric(20, 2), nullable=True))
    op.add_column('withdrawal_requests', sa.Column('channel', sa.String(20), nullable=True))
    op.add_column('withdrawal_requests', sa.Column('payout_currency', sa.String(3), nullable=True))
    op.add_column('withdrawal_requests', sa.Column('payout_amount', sa.Numeric(20, 2), nullable=True))
    op.add_column('withdrawal_requests', sa.Column('fee', sa.Numeric(20, 2), nullable=False, server_default='0'))


def downgrade() -> None:
    for col in ('fee', 'payout_amount', 'payout_currency', 'channel'):
        op.drop_column('withdrawal_requests', col)
    for col in ('credit_amount', 'credit_currency', 'channel'):
        op.drop_column('funding_requests', col)
    op.drop_index('uq_wallet_cards_user_currency_primary', table_name='wallet_cards')
    op.drop_constraint('ck_wallet_cards_wallet_type', 'wallet_cards', type_='check')
    op.drop_column('wallet_cards', 'wallet_type')
