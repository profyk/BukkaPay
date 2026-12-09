"""Merchant branding: uploaded logo (bytes + type), brand colour, tagline. Additive.

Revision ID: 0080_merchant_branding
Revises: 0079_core_feature_flags
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0080_merchant_branding'
down_revision: Union[str, None] = '0079_core_feature_flags'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("merchants", sa.Column("logo_image", sa.LargeBinary()))
    op.add_column("merchants", sa.Column("logo_mime", sa.String(20)))
    op.add_column("merchants", sa.Column("brand_color", sa.String(7)))
    op.add_column("merchants", sa.Column("brand_tagline", sa.String(120)))


def downgrade() -> None:
    for c in ("brand_tagline", "brand_color", "logo_mime", "logo_image"):
        op.drop_column("merchants", c)
