"""Admin danger code: a hashed personal code (plus when it was set) asked,
with a reason, before destructive admin actions. Additive only: two nullable
columns, no table, so no RLS change.

Revision ID: 0047_admin_danger_code
Revises: 0046_merchant_plans
Create Date: 2026-11-29
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0047_admin_danger_code'
down_revision: Union[str, None] = '0046_merchant_plans'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('admin_users', sa.Column('danger_code_hash', sa.Text(), nullable=True))
    op.add_column('admin_users', sa.Column('danger_code_set_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('admin_users', 'danger_code_set_at')
    op.drop_column('admin_users', 'danger_code_hash')
