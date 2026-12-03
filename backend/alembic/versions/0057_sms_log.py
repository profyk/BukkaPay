"""SMS log: sms_messages (every text sent or received through BulkSMS) and sms_events (delivery reports and
replies as received). Additive; RLS on like every table.

Revision ID: 0057_sms_log
Revises: 0056_phone_verification
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0057_sms_log'
down_revision: Union[str, None] = '0056_phone_verification'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sms_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),  # no FK: written outside the request
        sa.Column("to_number", sa.Text(), nullable=False),
        sa.Column("from_number", sa.Text(), nullable=True),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("provider_message_id", sa.String(64), nullable=True, unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("status_detail", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("credits", sa.Numeric(10, 2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("status_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_sms_messages_user_id", "sms_messages", ["user_id"])
    op.create_index("ix_sms_messages_created_at", "sms_messages", ["created_at"])
    op.create_index("ix_sms_messages_to_number", "sms_messages", ["to_number"])
    op.create_table(
        "sms_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("sms_message_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("sms_messages.id", ondelete="CASCADE"), nullable=True),
        sa.Column("provider_message_id", sa.String(64), nullable=True),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=True),
        sa.Column("status_detail", sa.Text(), nullable=True),
        sa.Column("applied", sa.Boolean(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sms_events_sms_message_id", "sms_events", ["sms_message_id"])
    op.create_index("ix_sms_events_provider_message_id", "sms_events", ["provider_message_id"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("sms_events")
    op.drop_table("sms_messages")
