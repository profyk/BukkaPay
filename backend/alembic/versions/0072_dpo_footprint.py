"""DPO Pay where it holds a licence and operates.

Coverage (card top-ups and payment-link cards), `planned` until the owner's launch secrets switch it on:
South Africa (backup to Stitch), Botswana, Namibia, Zambia, Malawi, Zimbabwe, Kenya, Uganda, Tanzania,
Rwanda, Ghana, Nigeria, Côte d'Ivoire, Ethiopia, Mauritius. Removes the still-`planned` coverage added by
0069 for Mozambique, Lesotho, Eswatini and Angola, where DPO's presence isn't confirmed.

Revision ID: 0072_dpo_footprint
Revises: 0071_southern_africa_currencies
Create Date: 2026-12-05
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0072_dpo_footprint'
down_revision: Union[str, None] = '0071_southern_africa_currencies'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DPO = {"ZA": "ZAR", "BW": "BWP", "NA": "NAD", "ZM": "ZMW", "MW": "MWK", "ZW": "USD", "KE": "KES", "UG": "UGX",
       "TZ": "TZS", "RW": "RWF", "GH": "GHS", "NG": "NGN", "CI": "XOF", "ET": "ETB", "MU": "MUR"}
UNCONFIRMED = ("MZ", "LS", "SZ", "AO")


def upgrade() -> None:
    ccys = sorted(set(DPO.values()) | {"USD"})
    op.execute(sa.text("UPDATE payment_providers SET currencies = CAST(:c AS jsonb), name = 'DPO Pay (Network)' "
                       "WHERE code = 'dpo'").bindparams(c=json.dumps(ccys)))
    op.execute(sa.text(
        "DELETE FROM provider_countries WHERE status = 'planned' AND country_code = ANY(:cc) "
        "AND provider_id IN (SELECT id FROM payment_providers WHERE code = 'dpo')").bindparams(cc=list(UNCONFIRMED)))
    for cc, ccy in DPO.items():
        currencies = [ccy] if ccy == "USD" else [ccy, "USD"]
        op.execute(sa.text(
            "INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status, notes) "
            "SELECT p.id, :cc, CAST('[\"collect_card\"]' AS jsonb), CAST(:ccys AS jsonb), 'planned', :notes "
            "FROM payment_providers p WHERE p.code = 'dpo' AND EXISTS (SELECT 1 FROM countries WHERE code = :cc) "
            "AND NOT EXISTS (SELECT 1 FROM provider_countries c WHERE c.provider_id = p.id AND c.country_code = :cc)"
        ).bindparams(cc=cc, ccys=json.dumps(currencies),
                     notes="DPO Pay card acceptance" + (" (backup to Stitch)" if cc == "ZA" else "")))


def downgrade() -> None:
    added = [c for c in DPO if c not in ("BW", "NA", "ZM", "MW")]
    op.execute(sa.text(
        "DELETE FROM provider_countries WHERE status = 'planned' AND country_code = ANY(:cc) "
        "AND provider_id IN (SELECT id FROM payment_providers WHERE code = 'dpo')").bindparams(cc=added))
