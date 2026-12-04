"""Paynow (Zimbabwe collections) as a payment provider: inactive, Zimbabwe coverage `planned`, so nothing routes
to it until the owner activates it in Admin → Network → Providers and the feature flag. Data only; additive.

Revision ID: 0066_paynow_provider
Revises: 0065_contribution_campaigns
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db import rls

revision: str = '0066_paynow_provider'
down_revision: Union[str, None] = '0065_contribution_campaigns'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Payment-link payments collected through Paynow (EcoCash, OneMoney, InnBucks, O'mari, cards).
    op.execute("ALTER TYPE invoice_payment_method ADD VALUE IF NOT EXISTS 'paynow'")
    op.execute(sa.text(
        "INSERT INTO payment_providers (code, name, provider_type, country_code, currencies, methods, mode, status, "
        "webhook_status, limits, credentials_ref) "
        "SELECT 'paynow', 'Paynow (Zimbabwe)', 'psp', 'ZW', CAST('[\"USD\"]' AS jsonb), "
        "CAST('[\"mobile_money\", \"card\"]' AS jsonb), 'sandbox', 'inactive', 'not_configured', CAST('{}' AS jsonb), "
        "'PAYNOW_INTEGRATION_ID, PAYNOW_INTEGRATION_KEY' "
        "WHERE NOT EXISTS (SELECT 1 FROM payment_providers WHERE code = 'paynow') "
        "AND EXISTS (SELECT 1 FROM countries WHERE code = 'ZW')"))
    op.execute(sa.text(
        "INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status, notes) "
        "SELECT p.id, 'ZW', CAST('[\"collect_mobile_money\", \"collect_card\"]' AS jsonb), CAST('[\"USD\"]' AS jsonb), "
        "'planned', 'EcoCash, OneMoney, InnBucks, O''mari (express); cards and Zimswitch on Paynow''s page' "
        "FROM payment_providers p WHERE p.code = 'paynow' "
        "AND NOT EXISTS (SELECT 1 FROM provider_countries c WHERE c.provider_id = p.id AND c.country_code = 'ZW')"))
    op.execute(rls.ENABLE)


def downgrade() -> None:
    # The enum value 'paynow' stays (Postgres can't drop enum values); harmless when unused.
    op.execute(sa.text("DELETE FROM payment_providers WHERE code = 'paynow' AND status = 'inactive'"))
