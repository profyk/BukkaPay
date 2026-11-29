"""Every country in the world becomes known (ISO code, name, dial code, main
currency, region; flags are derived from the code). Data only and additive:
new countries start `planned` with nothing ready, existing countries and
their statuses are untouched, so nothing opens for sign-up until an admin
unlocks it (readiness checklist + danger code).

Revision ID: 0048_world_countries
Revises: 0047_admin_danger_code
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = '0048_world_countries'
down_revision: Union[str, None] = '0047_admin_danger_code'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    from app.reference import world_seed

    bind = op.get_bind()
    for stmt, params in world_seed.statements():
        bind.execute(stmt, params)


def downgrade() -> None:
    # Reference data only; leaving the rows is harmless and keeps any admin edits.
    pass
