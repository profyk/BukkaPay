"""Make every country in the world *known* (app.reference.world): currencies,
countries and their currency link. All additive and idempotent: existing rows
(the African countries, South Africa's pilot status, enabled wallets) are never
changed, only blanks (ISO3, numeric code, dial code) are filled in.

Every new country starts `planned` with nothing ready, so it can't be used for
sign-up until an admin works through its readiness checklist and opens it
(which needs their danger code). Used by migration 0048 and the test/local
bootstrap."""

from __future__ import annotations

import json

from sqlalchemy import text

from app.reference.world import WORLD, WORLD_CURRENCIES

_KYC = json.dumps({"wallet": 1, "cross_border": 2})


def statements() -> list[tuple]:
    out: list[tuple] = []
    for code, (name, symbol, decimals) in sorted(WORLD_CURRENCIES.items()):
        out.append((text(
            "INSERT INTO currencies (code, name, symbol, decimals, status, wallet_enabled) "
            "VALUES (:code, :name, :symbol, :decimals, 'active', false) ON CONFLICT (code) DO NOTHING"),
            {"code": code, "name": name, "symbol": symbol[:8], "decimals": min(int(decimals), 4)}))
    for code, (iso3, numeric, name, dial, ccy, region) in sorted(WORLD.items()):
        if not ccy:  # Antarctica: no currency, nothing to open
            continue
        out.append((text(
            "INSERT INTO countries (code, name, region, dial_code, default_currency, status, compliance_approved, "
            "custodian_ready, provider_ready, kyc_requirements, iso3, numeric_code) VALUES (:code, :name, :region, "
            ":dial, :ccy, 'planned', false, false, false, CAST(:kyc AS jsonb), :iso3, :num) "
            "ON CONFLICT (code) DO NOTHING"),
            {"code": code, "name": name, "region": region, "dial": dial, "ccy": ccy, "kyc": _KYC,
             "iso3": iso3, "num": numeric}))
        out.append((text(
            "UPDATE countries SET iso3 = COALESCE(iso3, :iso3), numeric_code = COALESCE(numeric_code, :num), "
            "dial_code = COALESCE(dial_code, :dial) WHERE code = :code"),
            {"code": code, "iso3": iso3, "num": numeric, "dial": dial}))
        out.append((text(
            "INSERT INTO country_currencies (country_code, currency_code, wallet_enabled) "
            "VALUES (:code, :ccy, false) ON CONFLICT DO NOTHING"), {"code": code, "ccy": ccy}))
    return out
