"""Ecobank as the safeguarding bank for West and East Africa, and live card checkout on payment links.

* Ecobank custodians (`prospect`, country link `pending` primary): West Africa (Nigeria, Ghana, the
  West African CFA countries, Guinea, Sierra Leone, Liberia, Gambia, Cabo Verde) and East Africa (Kenya,
  Uganda, Tanzania, Rwanda, Burundi, South Sudan). Access Bank stays the safeguarding bank for Southern
  Africa (migration 0069). Confirm each country with Ecobank before activating; activation also needs the
  country unlocked (Africa rollout readiness).
* link_checkouts.redirect_url: the acquirer's hosted card page for payment-link card payments.

Revision ID: 0070_ecobank_link_card_checkout
Revises: 0069_card_topups_access_bank
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db import rls

revision: str = '0070_ecobank_link_card_checkout'
down_revision: Union[str, None] = '0069_card_topups_access_bank'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ECOBANK = {  # country: (name, local currency, role)
    # West Africa
    "NG": ("Ecobank Nigeria", "NGN", "primary"), "GH": ("Ecobank Ghana", "GHS", "primary"),
    "CI": ("Ecobank Côte d'Ivoire", "XOF", "primary"), "SN": ("Ecobank Senegal", "XOF", "primary"),
    "BJ": ("Ecobank Benin", "XOF", "primary"), "TG": ("Ecobank Togo", "XOF", "primary"),
    "BF": ("Ecobank Burkina Faso", "XOF", "primary"), "ML": ("Ecobank Mali", "XOF", "primary"),
    "NE": ("Ecobank Niger", "XOF", "primary"), "GW": ("Ecobank Guinea-Bissau", "XOF", "primary"),
    "GN": ("Ecobank Guinea", "GNF", "primary"), "SL": ("Ecobank Sierra Leone", "SLE", "primary"),
    "LR": ("Ecobank Liberia", "LRD", "primary"), "GM": ("Ecobank Gambia", "GMD", "primary"),
    "CV": ("Ecobank Cabo Verde", "CVE", "primary"),
    # East Africa
    "KE": ("Ecobank Kenya", "KES", "primary"), "UG": ("Ecobank Uganda", "UGX", "primary"),
    "TZ": ("Ecobank Tanzania", "TZS", "primary"), "RW": ("Ecobank Rwanda", "RWF", "primary"),
    "BI": ("Ecobank Burundi", "BIF", "primary"), "SS": ("Ecobank South Sudan", "SSP", "primary"),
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
