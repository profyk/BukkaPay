"""Payment orchestration: which provider may do what, where — one answer for the whole platform.

Three independent facts must all hold before money is routed to a provider:

1. CODE     — BukkaPay has an adapter that really implements the capability
              (`IMPLEMENTATIONS` below; "mock_only" never counts in production).
2. CONTRACT — an admin has the provider `active`, in the right mode, and its
              coverage in the country is `live` for that capability and currency
              (payment_providers / provider_countries, Admin → Network → Providers).
3. FEATURE  — the product feature using it is switched on (app.features).

Nothing here invents a provider capability: the table describes the adapters
that exist in this repository. A provider that isn't listed has no adapter.

Adapters (existing modules, not re-written):
  yellowcard   app/payments/yellowcard_service.py, app/payments/merchant_payouts.py, app/payouts/africa_rails.py
  rain         app/cards/rain.py (card issuer; live calls wait for Rain's API documentation access)
  paymentology app/cards/paymentology.py (stub: no contract)
  onafriq      app/payouts/onafriq.py (stub: needs the vendor's API docs; payouts and webhooks refuse)
  paynow       app/integrations/paynow.py + app/payments/paynow_service.py — Zimbabwe collections (EcoCash,
               OneMoney, InnBucks, O'mari; cards/Zimswitch on Paynow's page). Paynow has no payout API.
  zim_momo     app/payouts/africa_rails.ZimMomoRail — the Zimbabwe PSP slot (see
               docs/ecosystem/zimbabwe-psp-onboarding.md); mock until a PSP is contracted
  sandbox      simulated rail for development
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.platform import PaymentProvider, ProviderCountry

CAPABILITIES = (
    "collect_bank", "collect_mobile_money", "collect_card",  # money in
    "payout_bank", "payout_mobile_money",                     # money out
    "card_issuing", "refund", "status", "webhook", "reconcile",
)

IMPLEMENTED, MOCK_ONLY, NOT_IMPLEMENTED = "implemented", "mock_only", "not_implemented"

# What the code in this repository can do per provider. Update only together with the adapter.
IMPLEMENTATIONS: dict[str, dict[str, str]] = {
    "yellowcard": {"collect_bank": IMPLEMENTED, "collect_mobile_money": IMPLEMENTED,
                   "payout_bank": IMPLEMENTED, "payout_mobile_money": IMPLEMENTED,
                   "status": IMPLEMENTED, "webhook": IMPLEMENTED},
    "rain": {"card_issuing": IMPLEMENTED, "webhook": IMPLEMENTED},
    "paymentology": {"card_issuing": NOT_IMPLEMENTED},
    # A stub until Onafriq's API documentation arrives: every call raises RailUnavailable (QA 2026-12-05;
    # it was listed "implemented", which would have let an admin route money to it).
    "onafriq": {"payout_bank": NOT_IMPLEMENTED, "payout_mobile_money": NOT_IMPLEMENTED, "status": NOT_IMPLEMENTED,
                "webhook": NOT_IMPLEMENTED, "reconcile": NOT_IMPLEMENTED},
    "zim_momo": {"payout_mobile_money": MOCK_ONLY, "collect_mobile_money": NOT_IMPLEMENTED,
                 "status": MOCK_ONLY, "webhook": MOCK_ONLY},
    "paynow": {"collect_mobile_money": IMPLEMENTED, "collect_card": IMPLEMENTED, "status": IMPLEMENTED,
               "webhook": IMPLEMENTED},
    "sandbox": {c: MOCK_ONLY for c in ("collect_bank", "payout_bank", "status", "webhook")},
    "stitch": {},  # retired: replaced by Yellow Card (2026-11-30)
}


@dataclass
class Route:
    provider: str
    name: str
    capability: str
    country: str
    currencies: list[str]
    mode: str


def implementation(code: str, capability: str) -> str:
    return IMPLEMENTATIONS.get(code, {}).get(capability, NOT_IMPLEMENTED)


def usable_in_this_environment(code: str, capability: str) -> bool:
    state = implementation(code, capability)
    if state == IMPLEMENTED:
        return True
    return state == MOCK_ONLY and not get_settings().is_production


async def eligible(db: AsyncSession, *, capability: str, country: str, currency: str | None = None) -> list[Route]:
    """Providers that may do `capability` for `country` (and `currency`) right now, best first.
    Empty list = nobody: the caller must refuse, never guess."""
    if capability not in CAPABILITIES:
        return []
    rows = (await db.execute(
        select(ProviderCountry, PaymentProvider)
        .join(PaymentProvider, PaymentProvider.id == ProviderCountry.provider_id)
        .where(ProviderCountry.country_code == country.upper(), ProviderCountry.status == "live",
               PaymentProvider.status == "active")
    )).all()
    out = []
    for coverage, provider in rows:
        if capability not in (coverage.capabilities or []):
            continue
        currencies = [c.upper() for c in (coverage.currencies or [])]
        if currency and currencies and currency.upper() not in currencies:
            continue
        if get_settings().is_production and provider.mode != "production":
            continue
        if not usable_in_this_environment(provider.code, capability):
            continue
        out.append(Route(provider.code, provider.name, capability, country.upper(), currencies, provider.mode))
    # Priority: admins order providers through `limits.priority` (lower first), then name.
    priority = {p.code: int((p.limits or {}).get("priority", 100)) for _, p in rows}
    return sorted(out, key=lambda r: (priority.get(r.provider, 100), r.name))


async def matrix(db: AsyncSession) -> list[dict]:
    """Admin view: per provider, what the code can do, where the contract says it's live, and whether
    its credentials are present (by env-var name only — never the value)."""
    import os

    providers = (await db.execute(select(PaymentProvider).order_by(PaymentProvider.name))).scalars().all()
    coverage = (await db.execute(select(ProviderCountry))).scalars().all()
    by_provider: dict = {}
    for c in coverage:
        by_provider.setdefault(c.provider_id, []).append(c)
    out = []
    for p in providers:
        refs = [r.strip() for r in (p.credentials_ref or "").replace(";", ",").split(",") if r.strip()]
        out.append({
            "code": p.code, "name": p.name, "type": p.provider_type, "status": p.status, "mode": p.mode,
            "webhookStatus": p.webhook_status, "lastHealthAt": p.last_health_at.isoformat() if p.last_health_at else None,
            "implementation": {cap: implementation(p.code, cap) for cap in CAPABILITIES
                               if implementation(p.code, cap) != NOT_IMPLEMENTED or cap in IMPLEMENTATIONS.get(p.code, {})},
            "hasAdapter": p.code in IMPLEMENTATIONS and bool(IMPLEMENTATIONS[p.code]),
            "credentials": [{"name": r, "present": bool(os.environ.get(r))} for r in refs],
            "coverage": [{"country": c.country_code, "status": c.status, "capabilities": c.capabilities or [],
                          "currencies": c.currencies or []} for c in sorted(by_provider.get(p.id, []),
                                                                            key=lambda c: c.country_code)],
        })
    return out
