"""Southern Africa currencies everywhere: swap pairs and local ⇄ USD wallet move fees for Namibia, Zambia,
Mozambique, Lesotho, Eswatini, Malawi and Angola (app.reference.rails_seed). Data only, additive, never
overwrites admin edits. Local wallets in those countries still open only through LOCAL_WALLET_COUNTRIES,
once the country's safeguarding trust account is open.

Revision ID: 0071_southern_africa_currencies
Revises: 0070_ecobank_link_card_checkout
Create Date: 2026-12-05
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0071_southern_africa_currencies'
down_revision: Union[str, None] = '0070_ecobank_link_card_checkout'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from app.reference import rails_seed

    bind = op.get_bind()
    for stmt, params in rails_seed.statements(with_pairs=True):
        bind.execute(stmt, params)


def downgrade() -> None:
    pass  # seeded reference data may already carry admin edits; leave it
