"""Developer platform: scoped live/test API keys with rotation expiry (merchant_api_keys gains scopes, mode,
expires_at — existing keys keep their checkout-link access), api_request_logs and webhook_deliveries.
Additive; RLS on.

Revision ID: 0062_developer_platform
Revises: 0061_merchant_global_payouts
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0062_developer_platform'
down_revision: Union[str, None] = '0061_merchant_global_payouts'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column("merchant_api_keys", sa.Column("scopes", postgresql.JSONB(), nullable=True))
    op.add_column("merchant_api_keys", sa.Column("mode", sa.String(8), nullable=False, server_default="live"))
    op.add_column("merchant_api_keys", sa.Column("expires_at", TS, nullable=True))
    op.create_check_constraint("ck_merchant_api_keys_mode", "merchant_api_keys", "mode IN ('live','test')")

    op.create_table(
        "api_request_logs",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("api_key_id", UUID, nullable=True), sa.Column("key_prefix", sa.String(16), nullable=True),
        sa.Column("method", sa.String(8), nullable=False), sa.Column("path", sa.Text(), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False), sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("ip", sa.String(64), nullable=True), sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_api_request_logs_merchant_created", "api_request_logs", ["merchant_id", "created_at"])

    op.create_table(
        "webhook_deliveries",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("endpoint_id", UUID, sa.ForeignKey("merchant_webhook_endpoints.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("event_id", sa.String(40), nullable=False), sa.Column("event_type", sa.String(60), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False), sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False), sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True), sa.Column("last_attempt_at", TS, nullable=True),
        sa.Column("delivered_at", TS, nullable=True), sa.Column("replay_of", UUID, nullable=True),
        sa.Column("replayed_by", sa.String(60), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('pending','succeeded','failed')", name="ck_webhook_deliveries_status"),
    )
    op.create_index("ix_webhook_deliveries_endpoint_id", "webhook_deliveries", ["endpoint_id"])
    op.create_index("ix_webhook_deliveries_event_id", "webhook_deliveries", ["event_id"])
    op.create_index("ix_webhook_deliveries_merchant_created", "webhook_deliveries", ["merchant_id", "created_at"])
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.drop_table("webhook_deliveries")
    op.drop_table("api_request_logs")
    op.drop_constraint("ck_merchant_api_keys_mode", "merchant_api_keys", type_="check")
    for col in ("expires_at", "mode", "scopes"):
        op.drop_column("merchant_api_keys", col)
