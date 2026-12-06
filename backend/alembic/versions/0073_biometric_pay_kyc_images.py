"""Confirm payments with Face ID / fingerprint (biometric_payment_keys) and photos of the ID document on
identity verification (users.kyc_document_front_url / kyc_document_back_url / kyc_selfie_url).
Additive; RLS on.

Revision ID: 0073_biometric_pay_kyc_images
Revises: 0072_dpo_footprint
Create Date: 2026-12-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls

revision: str = '0073_biometric_pay_kyc_images'
down_revision: Union[str, None] = '0072_dpo_footprint'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "biometric_payment_keys",
        sa.Column("id", UUID, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("revoked_reason", sa.String(40), nullable=True),
    )
    op.create_index("ix_biometric_payment_keys_user_id", "biometric_payment_keys", ["user_id"])
    for col in ("kyc_document_front_url", "kyc_document_back_url", "kyc_selfie_url"):
        op.add_column("users", sa.Column(col, sa.Text(), nullable=True))
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for col in ("kyc_selfie_url", "kyc_document_back_url", "kyc_document_front_url"):
        op.drop_column("users", col)
    op.drop_table("biometric_payment_keys")
