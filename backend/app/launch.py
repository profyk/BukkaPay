"""Launch from secrets: `python -m app.launch sync` (runs on every deploy, after migrations) and
`python -m app.launch check` (prints what's still missing).

The owner's job at launch is to put partner credentials on the server. Everything that follows from a
credential is done here, idempotently, on every deploy:

  credential set (see CREDENTIALS)      → provider `active`, its coverage `live` in LAUNCH_COUNTRIES
  SAFEGUARDING_ACCOUNTS="CC:ref,…"      → that country's primary custodian bank + country link `active`
  COMPLIANCE_SIGNOFFS="CC=regulator|licence model,…"
                                        → the country's compliance sign-off, recorded as by "deploy (owner)"
  launch country with no limits         → default KYC-tier limits, scaled from South Africa's
  launch country's local currency       → wallets enabled
  then each launch country whose readiness checklist passes → `live`

Partner modes themselves switch from credentials in app.core.config (`auto`). Nothing here ever turns a
partner, country or bank *off*: removing a secret stops that partner at the next start-up through its mode,
and suspending stays an admin action. Countries that aren't ready stay closed and are listed by `check`.
"""
from __future__ import annotations

import asyncio
import sys
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import log


def _creds() -> dict[str, tuple[bool, str]]:
    """provider code → (credentials present, which secrets)."""
    s = get_settings()
    return {
        "yellowcard": (bool(s.yellowcard_api_key and s.yellowcard_api_secret),
                       "YELLOWCARD_API_KEY, YELLOWCARD_API_SECRET, YELLOWCARD_WEBHOOK_SECRET"),
        "stitch": (bool(s.stitch_client_id and s.stitch_client_secret and s.bukkapay_account_number),
                   "STITCH_CLIENT_ID, STITCH_CLIENT_SECRET, BUKKAPAY_ACCOUNT_NUMBER (+ BANK_ID, BRANCH_CODE)"),
        "dpo": (bool(s.dpo_company_token and s.dpo_service_type), "DPO_COMPANY_TOKEN, DPO_SERVICE_TYPE"),
        "paynow": (bool(s.paynow_integration_id and s.paynow_integration_key),
                   "PAYNOW_INTEGRATION_ID, PAYNOW_INTEGRATION_KEY"),
        "smile_id": (bool(s.smile_id_partner_id and s.smile_id_api_key and not s.smile_id_sandbox),
                     "SMILE_ID_PARTNER_ID, SMILE_ID_API_KEY, SMILE_ID_SANDBOX=false"),
        "rain": (bool(s.rain_api_key), "RAIN_API_KEY, RAIN_BASE_URL, RAIN_WEBHOOK_SECRET, RAIN_COLLATERAL_ADDRESS"),
    }


# Not switchable by a secret yet: code still waits for the partner's API docs.
NEEDS_CODE = {
    "stitch_card": "Stitch card API adapter (TODO(vendor-docs) in app/integrations/card_acquirers.py)",
    "onafriq": "Onafriq API adapter (TODO(vendor-docs) in app/payouts/onafriq.py)",
}

# Server secrets every launch needs, beyond partners (grouped for `check`). "A|B" = either name will do.
PLATFORM_SECRETS = {
    "Core": ["DATABASE_URL", "REDIS_URL", "SECRET_KEY", "ADMIN_API_KEY", "CARD_DATA_KEY", "LEDGER_SEAL_KEY",
             "ALLOWED_ORIGINS", "API_BASE_URL", "APP_URL"],
    "Sign-in": ["GOOGLE_CLIENT_ID|GOOGLE_CLIENT_IDS"],  # ID tokens are verified; no client secret is used
    "Flights": ["DUFFEL_ACCESS_TOKEN"],
    "Native push": ["EXPO_ACCESS_TOKEN"],
    "Email & SMS": ["RESEND_API_KEY", "BULKSMS_TOKEN_ID", "BULKSMS_TOKEN_SECRET"],
    "Push": ["VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY"],
    "Screening": ["SCREENING_API_URL", "SCREENING_API_KEY"],
    "Storage & auth": ["SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"],
    "Security": ["TURNSTILE_SECRET_KEY"],  # human check on website sign-in
}


def _set(name: str) -> bool:
    import os

    s = get_settings()
    return any(os.environ.get(n) or getattr(s, n.lower(), None) for n in name.split("|"))


def _launch_countries() -> list[str]:
    return [c.strip().upper() for c in (get_settings().launch_countries or "").split(",") if len(c.strip()) == 2]


def _pairs(raw: str | None, sep: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (raw or "").split(","):
        cc, _, rest = part.strip().partition(sep)
        if len(cc.strip()) == 2 and rest.strip():
            out[cc.strip().upper()] = rest.strip()
    return out


async def _providers(db: AsyncSession, countries: list[str], report: list[str]) -> None:
    from app.models.platform import PaymentProvider, ProviderCountry

    prod = get_settings().is_production
    for code, (ok, _) in _creds().items():
        if not ok:
            continue
        p = (await db.execute(select(PaymentProvider).where(PaymentProvider.code == code))).scalar_one_or_none()
        if p is None and code == "rain":  # the card issuer has no catalogue row: create it
            p = PaymentProvider(code="rain", name="Rain (Visa cards)", provider_type="card", country_code=None,
                                currencies=["USD"], methods=["card"], mode="production" if prod else "sandbox",
                                status="inactive", webhook_status="configured", limits={},
                                credentials_ref="RAIN_API_KEY")
            db.add(p)
            await db.flush()
        if p is None:
            report.append(f"{code}: credentials set but no provider row (run migrations)")
            continue
        if p.status in ("inactive", "degraded"):
            p.status = "active"
        if prod:
            p.mode = "production"
        rows = {pc.country_code: pc for pc in (await db.execute(
            select(ProviderCountry).where(ProviderCountry.provider_id == p.id))).scalars()}
        for cc in countries:
            pc = rows.get(cc)
            if pc is None and code in ("rain", "smile_id"):
                pc = ProviderCountry(provider_id=p.id, country_code=cc, status="planned",
                                     capabilities=["card_issuing"] if code == "rain" else ["kyc"],
                                     currencies=["USD"] if code == "rain" else [])
                db.add(pc)
            if pc is not None and pc.status != "suspended" and pc.status != "live":
                pc.status = "live"
                report.append(f"{code}: live in {cc}")
    await db.flush()


async def _custodians(db: AsyncSession, report: list[str]) -> None:
    from app.models.platform import Country, CountryCustodian, Custodian

    for cc, ref in _pairs(get_settings().safeguarding_accounts, ":").items():
        country = await db.get(Country, cc)
        if country is None:
            continue
        links = (await db.execute(select(CountryCustodian).where(
            CountryCustodian.country_code == cc, CountryCustodian.role == "primary",
            CountryCustodian.status.in_(("pending", "active")))
            .order_by(CountryCustodian.currency_code == country.default_currency))).scalars().all()
        link = next((x for x in links if x.currency_code == country.default_currency), links[0] if links else None)
        if link is None:
            report.append(f"{cc}: SAFEGUARDING_ACCOUNTS set but no custodian bank registered (run migrations)")
            continue
        custodian = await db.get(Custodian, link.custodian_id)
        if custodian is None:
            report.append(f"{cc}: the custodian bank linked to this country is missing")
            continue
        if custodian.status in ("prospect", "onboarding"):
            custodian.status = "active"
        if link.status == "pending":
            link.status = "active"
            report.append(f"{cc}: {custodian.name} trust account active")
        link.settlement_account_ref = ref[:200]
    await db.flush()


async def _compliance(db: AsyncSession, report: list[str]) -> None:
    from app.models.platform import Country
    from app.network import countries as svc

    for cc, value in _pairs(get_settings().compliance_signoffs, "=").items():
        regulator, _, model = value.partition("|")
        country = await db.get(Country, cc)
        if country is None or country.compliance_approved or not (regulator.strip() and model.strip()):
            continue
        await svc.record_compliance(db, country, approved=True, actor="deploy (owner, COMPLIANCE_SIGNOFFS)",
                                    regulator=regulator.strip(), licence_model=model.strip(), notes=None)
        report.append(f"{cc}: compliance sign-off recorded ({regulator.strip()}, {model.strip()})")


async def _limits_and_wallets(db: AsyncSession, countries: list[str], report: list[str]) -> None:
    from app.models.platform import Country, CountryCurrency, TransactionLimit
    from app.models.reference import Currency
    from app.payments.card_topup import _FALLBACK_PER_USD
    from app.reference import seed

    for cc in countries:
        country = await db.get(Country, cc)
        if country is None:
            continue
        ccy = country.default_currency
        cur = await db.get(Currency, ccy)
        ccur = await db.get(CountryCurrency, (cc, ccy))
        if cur is not None and not cur.wallet_enabled:
            cur.wallet_enabled = True
        if ccur is not None and not ccur.wallet_enabled:
            ccur.wallet_enabled = True
        have = (await db.execute(select(func.count()).select_from(TransactionLimit).where(
            TransactionLimit.country_code == cc, TransactionLimit.active.is_(True)))).scalar_one()
        if have:
            continue
        zar = _FALLBACK_PER_USD["ZAR"]
        per_usd = Decimal(1) if ccy == "USD" else _FALLBACK_PER_USD.get(ccy)
        if per_usd is None:
            report.append(f"{cc}: no default limits for {ccy}; add them in Admin → Fees & Limits")
            continue
        factor = per_usd / zar

        def conv(v: str | None) -> Decimal | None:
            if v is None:
                return None
            return (Decimal(v) * factor).quantize(Decimal("1"), rounding=ROUND_DOWN)

        for product, level, mn, mx, daily, monthly in seed.LIMITS:
            db.add(TransactionLimit(product=product, country_code=cc, currency=ccy, kyc_level=level,
                                    per_transaction_min=conv(mn), per_transaction_max=conv(mx),
                                    daily_max=conv(daily), monthly_max=conv(monthly), active=True))
        report.append(f"{cc}: default {ccy} limits added (scaled from South Africa's)")
    await db.flush()


async def _open_countries(db: AsyncSession, countries: list[str], report: list[str]) -> dict[str, list[str]]:
    from app.core.errors import ApiError
    from app.models.features import FeatureFlag
    from app.models.platform import Country
    from app.network import countries as svc

    blocked: dict[str, list[str]] = {}
    for cc in countries:
        country = await db.get(Country, cc)
        if country is None:
            blocked[cc] = ["unknown country code"]
            continue
        if cc == "ZW" and _creds()["paynow"][0]:
            flag = await db.get(FeatureFlag, "provider.zimbabwe_psp")
            if flag is not None and flag.status != "live":
                flag.status = "live"
        check = await svc.readiness(db, country)
        if not check["ready"]:
            blocked[cc] = [i["label"] for i in check["items"] if i["required"] and not i["ok"]]
            continue
        if country.status != "live":
            try:
                await svc.set_status(db, country, "live")
                report.append(f"{cc}: open to customers (live)")
            except ApiError as e:
                blocked[cc] = [e.message]
    return blocked


async def sync(db: AsyncSession) -> dict:
    countries = _launch_countries()
    report: list[str] = []
    await _providers(db, countries, report)
    await _custodians(db, report)
    await _compliance(db, report)
    await _limits_and_wallets(db, countries, report)
    blocked = await _open_countries(db, countries, report)
    from app.core import sandbox

    report.extend(await sandbox.open_mock_rails(db))  # sandbox only: test money through the mock rail
    from app.governance import audit

    if report:
        await audit.record(db, actor_type="system", actor_id=None, actor_email=None, action="launch.sync",
                           target_type="platform", target_id=None, details={"changes": report}, ip=None)
    return {"changes": report, "blocked": blocked}


async def check(db: AsyncSession) -> dict:
    """Read-only: what's set, what's missing, which countries can open."""

    from app.models.platform import Country
    from app.network import countries as svc

    s = get_settings()
    partners = [{"provider": code, "ready": ok, "secrets": names} for code, (ok, names) in _creds().items()]
    platform = {group: [n.replace("|", " or ") for n in names if not _set(n)]
                for group, names in PLATFORM_SECRETS.items()}
    countries = []
    for cc in _launch_countries():
        country = await db.get(Country, cc)
        if country is None:
            continue
        r = await svc.readiness(db, country)
        countries.append({"country": cc, "status": country.status, "ready": r["ready"],
                          "missing": [i["label"] for i in r["items"] if i["required"] and not i["ok"]]})
    return {
        "production": s.is_production,
        "modes": {"yellowcard": s.yellowcard_env, "rain": s.rain_env, "cardTopUps": s.card_topup_mode,
                  "paymentLinkCards": s.acquirer_env or "off", "paynow": s.paynow_mode,
                  "stitchBankRails": s.stitch_wallet_rails},
        "partners": partners,
        "missingPlatformSecrets": {g: m for g, m in platform.items() if m},
        "safeguardingAccounts": sorted(_pairs(s.safeguarding_accounts, ":")),
        "countries": countries,
        "needsCodeFromPartnerDocs": NEEDS_CODE,
    }


async def _main(cmd: str) -> int:
    import json

    from app.db.base import get_session_factory

    async with get_session_factory()() as db:
        if cmd == "sync":
            try:
                out = await sync(db)
                await db.commit()
                log.info("launch_sync", **out)
            except Exception as e:  # noqa: BLE001 - never block a deploy (e.g. a security fix) on launch sync
                await db.rollback()
                log.error("launch_sync_failed", error=str(e), exc_info=e)
                out = {"error": str(e)}
        else:
            out = await check(db)
        print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1] if len(sys.argv) > 1 else "check")))
