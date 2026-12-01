"""Ledger tamper seal: an HMAC on every journal entry (app.ledger.seal).

New entries must carry a seal (CHECK ... NOT VALID: enforced for every new
row, existing rows are left as `legacy`). Additive.

Revision ID: 0052_ledger_seal
Revises: 0051_smart_card_routing_treasury
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0052_ledger_seal'
down_revision: Union[str, None] = '0051_smart_card_routing_treasury'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("journal_entries", sa.Column("seal", sa.String(64), nullable=True))
    op.add_column("journal_entries", sa.Column("seal_version", sa.SmallInteger(), nullable=True))
    op.execute("ALTER TABLE journal_entries ADD CONSTRAINT ck_journal_entries_sealed "
               "CHECK (seal IS NOT NULL AND seal_version IS NOT NULL) NOT VALID")


def downgrade() -> None:
    op.execute("ALTER TABLE journal_entries DROP CONSTRAINT IF EXISTS ck_journal_entries_sealed")
    op.drop_column("journal_entries", "seal_version")
    op.drop_column("journal_entries", "seal")
