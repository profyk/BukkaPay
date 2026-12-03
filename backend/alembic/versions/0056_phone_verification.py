"""Mobile number verification: users.phone_verified_at, set when the customer types back the code texted to
their number (BulkSMS). One verified number per open personal account. Additive: existing numbers start
unverified.

Revision ID: 0056_phone_verification
Revises: 0055_beneficiaries
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0056_phone_verification'
down_revision: Union[str, None] = '0055_beneficiaries'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_users_verified_personal_phone", "users", ["phone"], unique=True,
        postgresql_where=sa.text("phone_verified_at IS NOT NULL AND account_type = 'personal' AND deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_users_verified_personal_phone", table_name="users")
    op.drop_column("users", "phone_verified_at")
