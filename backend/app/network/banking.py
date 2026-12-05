"""Which bank / mobile-money providers a customer can use to add money to their
wallet or take it out, decided by THEIR country of residence.

Each country uses its own providers (provider_countries, edited in the admin
panel under Network → Providers): South Africa tops up and withdraws through
Stitch in ZAR; Botswana, Nigeria, Kenya… through the providers contracted
there, in their own currency. An option is usable only when

- the provider's coverage in that country is `live`,
- the provider itself is `active`, and
- BukkaPay has an integration for it (ADAPTERS);

anything else in the customer's country is listed as "coming soon" so the app
never offers a bank that can't actually move their money.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.platform import PaymentProvider, ProviderCountry

# Providers with a working integration, and the API routes the app uses for them.
# Yellow Card replaced Stitch for wallet top-ups and withdrawals (owner's decision, 2026-11-30).
ADAPTERS: dict[str, dict[str, str]] = {
    "yellowcard": {"collect_bank": "/api/wallet/topup/yellowcard", "collect_mobile_money": "/api/wallet/topup/yellowcard",
                   "payout_bank": "/api/wallet/withdraw/yellowcard",
                   "payout_mobile_money": "/api/wallet/withdraw/yellowcard"},
    "paynow": {"collect_mobile_money": "/api/wallet/topup/paynow", "collect_card": "/api/wallet/topup/paynow"},
    # Card top-ups across Southern Africa (app.payments.card_topup): Stitch in South Africa, DPO Pay elsewhere.
    # South African Instant EFT top-ups and bank withdrawals, back on when STITCH_WALLET_RAILS=true
    # (Stitch + Access Bank trust account as the South African setup; Yellow Card stays for USD).
    "stitch": {"collect_bank": "/api/wallet/topup/stitch", "payout_bank": "/api/wallet/withdraw/stitch"},
    "stitch_card": {"collect_card": "/api/wallet/topup/card"},
    "dpo": {"collect_card": "/api/wallet/topup/card"},
}

# Providers no longer offered for wallet top-ups/withdrawals. Stitch was replaced by Yellow Card on
# 2026-11-30; STITCH_WALLET_RAILS=true brings it back for South Africa (see _retired()).
RETIRED = {"stitch"}


def _retired(code: str) -> bool:
    if code == "stitch":
        from app.core.config import get_settings

        return not get_settings().stitch_wallet_rails
    return code in RETIRED
TOP_UP = ("collect_bank", "collect_mobile_money", "collect_card")
WITHDRAW = ("payout_bank", "payout_mobile_money")
_METHOD = {"collect_bank": "bank", "payout_bank": "bank", "collect_mobile_money": "mobile_money",
           "payout_mobile_money": "mobile_money", "collect_card": "card"}


def _short_name(name: str) -> str:
    return name.split(" (")[0].strip()


async def options(db: AsyncSession, country: str | None, currency: str | None = None) -> dict:
    """Top-up and withdrawal options for a customer in `country`."""
    out: dict = {"country": country, "topUp": [], "withdraw": []}
    if not country:
        return out
    rows = (await db.execute(
        select(ProviderCountry, PaymentProvider)
        .join(PaymentProvider, PaymentProvider.id == ProviderCountry.provider_id)
        .where(ProviderCountry.country_code == country.upper(), ProviderCountry.status != "suspended")
        .order_by(PaymentProvider.name)
    )).all()
    for coverage, provider in rows:
        if _retired(provider.code):
            continue
        currencies = [c.upper() for c in (coverage.currencies or [])]
        if currency and currencies and currency.upper() not in currencies:
            continue
        for capability in coverage.capabilities or []:
            bucket = "topUp" if capability in TOP_UP else "withdraw" if capability in WITHDRAW else None
            if bucket is None:
                continue
            route = ADAPTERS.get(provider.code, {}).get(capability)
            available = bool(route) and coverage.status == "live" and provider.status == "active"
            if provider.code == "paynow":  # also needs its keys on this server
                from app.integrations import paynow

                available = available and paynow.mode() != "off"
            if provider.code == "stitch":  # also needs Stitch's credentials and the trust account number
                from app.integrations import stitch as stitch_api

                available = available and stitch_api.is_stitch_payments_configured()
            if provider.code in ("stitch_card", "dpo"):  # also needs CARD_TOPUP_MODE on this server
                from app.integrations import card_acquirers

                available = available and card_acquirers.mode() != "off"
            out[bucket].append({
                "provider": provider.code, "name": _short_name(provider.name), "capability": capability,
                "method": _METHOD[capability], "currencies": currencies,
                "status": "available" if available else "coming_soon",
                "route": route if available else None,
            })
    for bucket in ("topUp", "withdraw"):
        # Usable options first; one "coming soon" entry per provider+method is enough.
        seen, merged = set(), []
        for o in sorted(out[bucket], key=lambda o: (o["status"] != "available", o["name"])):
            key = (o["provider"], o["method"])
            if key not in seen:
                seen.add(key)
                merged.append(o)
        out[bucket] = merged
    return out


async def require_live(db: AsyncSession, *, provider: str, country: str | None, capability: str,
                       currency: str) -> None:
    """Refuse a top-up/withdrawal through `provider` for a customer outside the
    countries (and currencies) where that provider is live for `capability`."""
    what = ("Card top-ups" if capability == "collect_card" else
            "Bank top-ups" if capability in TOP_UP else "Bank withdrawals")
    if not country:
        raise ApiError(f"{what} need your country of residence on your profile", status_code=403)
    row = (await db.execute(
        select(ProviderCountry, PaymentProvider)
        .join(PaymentProvider, PaymentProvider.id == ProviderCountry.provider_id)
        .where(PaymentProvider.code == provider, ProviderCountry.country_code == country.upper())
    )).first()
    if row is None:
        raise ApiError(f"{what} through this bank aren't available in your country", status_code=403)
    coverage, prov = row
    currencies = [c.upper() for c in (coverage.currencies or [])]
    if (coverage.status != "live" or prov.status != "active" or capability not in (coverage.capabilities or [])
            or (currencies and currency.upper() not in currencies)):
        raise ApiError(f"{what} through this bank aren't available in your country yet", status_code=403)


async def unavailable(db: AsyncSession, *, country: str | None, failed_provider: str, bucket: str,
                      message: str) -> ApiError:
    """Failover answer when a provider is down: a 503 that lists the other providers live in the customer's
    country for the same job (bucket "topUp" or "withdraw"), so the app offers them instead of a dead end."""
    alternatives = []
    if country:
        opts = await options(db, country)
        alternatives = [{"provider": o["provider"], "name": o["name"], "method": o["method"], "route": o["route"]}
                        for o in opts.get(bucket, []) if o["status"] == "available" and o["provider"] != failed_provider]
    err = ApiError(message + (" You can use " + ", ".join(sorted({a["name"] for a in alternatives})) + " instead."
                              if alternatives else ""), status_code=503)
    err.code = "provider_unavailable"
    err.extra = {"alternatives": alternatives}
    return err
