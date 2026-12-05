"""Card top-ups across Southern Africa and Access Bank as the safeguarding bank.

* funding_requests: card details the acquirer reports (last 4, brand, holder name, fingerprint; never
  the card number), the hold end (`funds_available_at`), and the statuses `refunded` / `charged_back`.
* Card acquirers as payment providers, inactive and `planned` everywhere: Stitch (South Africa) and
  DPO Pay (Botswana, Namibia, Zambia, Mozambique, Lesotho, Eswatini, Malawi, Angola). Nothing routes to
  them until the owner sets the provider active and the country coverage `live` in Admin → Network.
* Access Bank as each country's primary safeguarding custodian (trust account), status `prospect` and
  the country link `pending` until the trust account is open: South Africa, Botswana, Namibia, Zambia,
  Mozambique, Angola.

Data and additive columns only.

Revision ID: 0068_card_topups_access_bank
Revises: 0067_fk_lookup_indexes
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db import rls

revision: str = '0068_card_topups_access_bank'
down_revision: Union[str, None] = '0067_fk_lookup_indexes'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DPO_COUNTRIES = {"BW": "BWP", "NA": "NAD", "ZM": "ZMW", "MZ": "MZN", "LS": "LSL", "SZ": "SZL", "MW": "MWK",
                 "AO": "AOA"}
ACCESS_BANK = {"ZA": ("Access Bank South Africa", "ZAR"), "BW": ("Access Bank Botswana", "BWP"),
               "NA": ("Access Bank Namibia", "NAD"), "ZM": ("Access Bank Zambia", "ZMW"),
               "MZ": ("Access Bank Mozambique", "MZN"), "AO": ("Access Bank Angola", "AOA")}


def upgrade() -> None:
    op.add_column("funding_requests", sa.Column("card_last4", sa.String(4), nullable=True))
    op.add_column("funding_requests", sa.Column("card_brand", sa.String(20), nullable=True))
    op.add_column("funding_requests", sa.Column("cardholder_name", sa.String(200), nullable=True))
    op.add_column("funding_requests", sa.Column("card_fingerprint", sa.String(120), nullable=True))
    op.add_column("funding_requests", sa.Column("funds_available_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_funding_requests_card_fingerprint", "funding_requests", ["card_fingerprint"])
    # The hold lookup on every outbound payment: card top-ups of a wallet still inside their hold.
    op.execute("CREATE INDEX ix_funding_requests_card_hold ON funding_requests (wallet_card_id, funds_available_at) "
               "WHERE channel = 'card' AND status = 'completed'")
    op.drop_constraint("ck_funding_requests_status", "funding_requests", type_="check")
    op.create_check_constraint("ck_funding_requests_status", "funding_requests",
                               "status IN ('pending','completed','failed','review','refunded','charged_back')")

    for code, name, home, ccys, methods, creds in (
        ("stitch_card", "Stitch card payments (South Africa)", "ZA", ["ZAR"], ["card"], "Stitch card API credentials"),
        ("dpo", "DPO Pay (Southern Africa)", "BW", sorted(set(DPO_COUNTRIES.values()) | {"USD"}), ["card"],
         "DPO_COMPANY_TOKEN, DPO_SERVICE_TYPE"),
    ):
        op.execute(sa.text(
            "INSERT INTO payment_providers (code, name, provider_type, country_code, currencies, methods, mode, status, "
            "webhook_status, limits, credentials_ref) "
            "SELECT :code, :name, 'psp', :home, CAST(:ccys AS jsonb), CAST(:methods AS jsonb), 'sandbox', 'inactive', "
            "'not_configured', CAST('{}' AS jsonb), :creds "
            "WHERE NOT EXISTS (SELECT 1 FROM payment_providers WHERE code = :code) "
            "AND EXISTS (SELECT 1 FROM countries WHERE code = :home)"
        ).bindparams(code=code, name=name, home=home, ccys=_json(ccys), methods=_json(methods), creds=creds))

    coverage = [("stitch_card", "ZA", ["ZAR"], "Card top-ups into ZAR wallets (3-D Secure, hosted page)")]
    coverage += [("dpo", cc, [ccy, "USD"], f"Card top-ups in {ccy} (local wallet) or USD (core wallet)")
                 for cc, ccy in DPO_COUNTRIES.items()]
    for code, cc, ccys, notes in coverage:
        op.execute(sa.text(
            "INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status, notes) "
            "SELECT p.id, :cc, CAST('[\"collect_card\"]' AS jsonb), CAST(:ccys AS jsonb), 'planned', :notes "
            "FROM payment_providers p WHERE p.code = :code AND EXISTS (SELECT 1 FROM countries WHERE code = :cc) "
            "AND NOT EXISTS (SELECT 1 FROM provider_countries c WHERE c.provider_id = p.id AND c.country_code = :cc)"
        ).bindparams(code=code, cc=cc, ccys=_json(ccys), notes=notes))

    for cc, (name, ccy) in ACCESS_BANK.items():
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
            "SELECT :cc, :ccy, c.id, 'primary', 'pending', NULL, CAST('[\"card\", \"bank\"]' AS jsonb), "
            "CAST('[\"bank\"]' AS jsonb), CAST('{\"statement\": \"daily\"}' AS jsonb) "
            "FROM custodians c WHERE c.name = :name AND EXISTS (SELECT 1 FROM currencies WHERE code = :ccy) "
            "AND NOT EXISTS (SELECT 1 FROM country_custodians x WHERE x.custodian_id = c.id AND x.currency_code = :ccy)"
        ).bindparams(cc=cc, ccy=ccy, name=name))
    op.execute(rls.ENABLE)


def _json(values: list[str]) -> str:
    import json

    return json.dumps(values)


def downgrade() -> None:
    names = [n for n, _ in ACCESS_BANK.values()]
    op.execute(sa.text("DELETE FROM country_custodians WHERE status = 'pending' AND custodian_id IN "
                       "(SELECT id FROM custodians WHERE status = 'prospect' AND name = ANY(:names))"
                       ).bindparams(names=names))
    op.execute(sa.text("DELETE FROM custodians WHERE status = 'prospect' AND name = ANY(:names)").bindparams(names=names))
    op.execute("DELETE FROM provider_countries WHERE provider_id IN (SELECT id FROM payment_providers "
               "WHERE code IN ('stitch_card','dpo') AND status = 'inactive')")
    op.execute("DELETE FROM payment_providers WHERE code IN ('stitch_card','dpo') AND status = 'inactive'")
    op.drop_constraint("ck_funding_requests_status", "funding_requests", type_="check")
    op.create_check_constraint("ck_funding_requests_status", "funding_requests",
                               "status IN ('pending','completed','failed','review')")
    op.execute("DROP INDEX IF EXISTS ix_funding_requests_card_hold")
    op.drop_index("ix_funding_requests_card_fingerprint", "funding_requests")
    for col in ("funds_available_at", "card_fingerprint", "cardholder_name", "card_brand", "card_last4"):
        op.drop_column("funding_requests", col)
