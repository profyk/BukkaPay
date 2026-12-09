"""Merchant branding: uploaded logo (own table, so merchant rows never carry image bytes), brand colour, tagline.
Additive.

Revision ID: 0080_merchant_branding
Revises: 0079_core_feature_flags
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db import rls

revision: str = '0080_merchant_branding'
down_revision: Union[str, None] = '0079_core_feature_flags'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("merchants", sa.Column("brand_color", sa.String(7)))
    op.add_column("merchants", sa.Column("brand_tagline", sa.String(120)))
    op.execute("""
        CREATE TABLE IF NOT EXISTS merchant_logos (
            merchant_id UUID PRIMARY KEY REFERENCES merchants(id) ON DELETE CASCADE,
            image BYTEA NOT NULL,
            mime VARCHAR(20) NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    op.execute(rls.ENABLE)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS merchant_logos")
    for c in ("brand_tagline", "brand_color"):
        op.drop_column("merchants", c)
