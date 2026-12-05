"""Ecobank as a safeguarding bank, and live card checkout on payment links.

* Ecobank custodians (`prospect`, country link `pending`): primary in Zimbabwe and Malawi (no Access Bank
  there), backup next to Access Bank in Zambia and Mozambique. Confirm each country with Ecobank before
  activating.
* link_checkouts.redirect_url: the acquirer's hosted card page for payment-link card payments.

Revision ID: 0069_ecobank_link_card_checkout
Revises: 0068_card_topups_access_bank
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db import rls

revision: str = '0069_ecobank_link_card_checkout'
down_revision: Union[str, None] = '0068_card_topups_access_bank'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ECOBANK = {  # country: (name, local currency, role)
    "ZW": ("Ecobank Zimbabwe", "USD", "primary"),
    "MW": ("Ecobank Malawi", "MWK", "primary"),
    "ZM": ("Ecobank Zambia", "ZMW", "backup"),
    "MZ": ("Ecobank Mozambique", "MZN", "backup"),
}


def upgrade() -> None:
    op.add_column("link_checkouts", sa.Column("redirect_url", sa.Text(), nullable=True))
    for cc, (name, ccy, role) in ECOBANK.items():
        op.execute(sa.text(
            "INSERT INTO custodians (name, country_code, institution_type, status, integration_status, "
            "regulatory_status, safeguarding_arrangement, api_config_ref, contact) "
            "SELECT :name, :cc, 'bank', 'prospect', 'none', 'not_started', "
            "'Segregated trust account holding customer e-money balances 1:1, in line with the central bank''s "
            "safeguarding rules; daily statement for proof of reserve', NULL, CAST('{}' AS jsonb) "
            "WHERE EXISTS (SELECT 1 FROM countries WHERE code = :cc) "
            "AND NOT EXISTS (SELECT 1 FROM custodians WHERE name = :name)"
        ).bindparams(name=name, cc=cc))
        op.execute(sa.text(
            "INSERT INTO country_custodians (country_code, currency_code, custodian_id, role, status, "
            "settlement_account_ref, collection_methods, withdrawal_methods, reconciliation_settings) "
            "SELECT :cc, :ccy, c.id, :role, 'pending', NULL, CAST('[\"card\", \"bank\"]' AS jsonb), "
            "CAST('[\"bank\"]' AS jsonb), CAST('{\"statement\": \"daily\"}' AS jsonb) "
            "FROM custodians c WHERE c.name = :name AND EXISTS (SELECT 1 FROM currencies WHERE code = :ccy) "
            "AND NOT EXISTS (SELECT 1 FROM country_custodians x WHERE x.custodian_id = c.id AND x.currency_code = :ccy)"
        ).bindparams(cc=cc, ccy=ccy, role=role, name=name))
    op.execute(rls.ENABLE)


def downgrade() -> None:
    names = [n for n, _, _ in ECOBANK.values()]
    op.execute(sa.text("DELETE FROM country_custodians WHERE status = 'pending' AND custodian_id IN "
                       "(SELECT id FROM custodians WHERE status = 'prospect' AND name = ANY(:names))"
                       ).bindparams(names=names))
    op.execute(sa.text("DELETE FROM custodians WHERE status = 'prospect' AND name = ANY(:names)").bindparams(names=names))
    op.drop_column("link_checkouts", "redirect_url")
