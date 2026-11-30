"""Yellow Card as the local rail (South Africa, Botswana), default pricing for
LB<->IB moves / deposits / withdrawals, and the currency pairs the live FX feed
prices (swaps and send-abroad found no pairs in production). Data only,
additive, never overwrites admin edits: see app.reference.rails_seed.

Revision ID: 0050_yellowcard_and_pricing
Revises: 0049_dual_wallets_and_rails
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0050_yellowcard_and_pricing'
down_revision: Union[str, None] = '0049_dual_wallets_and_rails'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from app.reference import rails_seed

    bind = op.get_bind()
    for stmt, params in rails_seed.statements(with_pairs=True):
        bind.execute(stmt, params)


def downgrade() -> None:
    pass  # reference/pricing data: keep admin edits
