"""Beneficiaries: saved contacts point at the real BukkaPay user they pay, and remember when they were last
paid. Additive: two nullable columns on contacts; existing contacts whose username or wallet ID names a live
user are linked to that user.

Revision ID: 0055_beneficiaries
Revises: 0054_agent_fees_and_float
Create Date: 2026-12-02
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0055_beneficiaries'
down_revision: Union[str, None] = '0054_agent_fees_and_float'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("contacts", sa.Column("recipient_user_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("contacts", sa.Column("last_paid_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("contacts_recipient_user_id_fkey", "contacts", "users", ["recipient_user_id"], ["id"],
                          ondelete="CASCADE")
    op.create_index("ix_contacts_recipient_user_id", "contacts", ["recipient_user_id"])
    op.execute(
        "UPDATE contacts c SET recipient_user_id = u.id FROM users u "
        "WHERE c.recipient_user_id IS NULL AND u.deleted_at IS NULL AND u.id <> c.user_id "
        "AND (u.wallet_id = upper(trim(c.username)) OR u.username = ltrim(trim(c.username), '@'))"
    )


def downgrade() -> None:
    op.drop_index("ix_contacts_recipient_user_id", table_name="contacts")
    op.drop_constraint("contacts_recipient_user_id_fkey", "contacts", type_="foreignkey")
    op.drop_column("contacts", "last_paid_at")
    op.drop_column("contacts", "recipient_user_id")
