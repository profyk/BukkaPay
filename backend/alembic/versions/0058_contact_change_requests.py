"""Contact change requests: the audit trail and state of every email / mobile number change. A change needs a
code from the current contact AND the new contact, plus the customer's password or PIN; admins can only open,
resend or cancel a request. Additive; RLS on.

Revision ID: 0058_contact_change_requests
Revises: 0057_sms_log
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0058_contact_change_requests'
down_revision: Union[str, None] = '0057_sms_log'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "contact_change_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("old_value", sa.Text(), nullable=True),
        sa.Column("new_value", sa.Text(), nullable=False),
        sa.Column("old_channel", sa.String(8), nullable=False),
        sa.Column("old_destination", sa.Text(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("old_code_hash", sa.String(64), nullable=True),
        sa.Column("new_code_hash", sa.String(64), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("initiated_by", sa.String(8), nullable=False),
        sa.Column("admin_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("admin_note", sa.Text(), nullable=True),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.Text(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("codes_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(16), nullable=True),
        sa.CheckConstraint("kind IN ('email','phone')", name="ck_contact_change_kind"),
        sa.CheckConstraint("status IN ('pending','completed','cancelled','expired','failed')",
                           name="ck_contact_change_status"),
        sa.CheckConstraint("old_channel IN ('email','phone')", name="ck_contact_change_old_channel"),
    )
    op.create_index("ix_contact_change_requests_user_created", "contact_change_requests", ["user_id", "created_at"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("contact_change_requests")
