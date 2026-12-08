"""The public developer sandbox (ENV=sandbox).

Separate deployment and database; test money only. To make it usable without real email, SMS or document checks:

* Email and SMS one-time codes are not sent; the code is always ``CODE``.
* A business owner can mark their own business verified (``POST /api/sandbox/merchants/{id}/verify``), and a POS
  Connect application is approved at once.
* Top-ups go through the mock Yellow Card rail and ``POST /api/dev/yellowcard/simulate``.

None of this is reachable in production (``enabled()`` is False there) and the sandbox refuses to start with live
provider settings (``Settings.sandbox_never_live``).
"""
from app.core.config import get_settings

CODE = "000000"


def enabled() -> bool:
    return get_settings().is_sandbox


# The mock rail that adds test money ("Add money" → Simulate paid). In production its countries are opened by an admin
# once a partner contract is live; the sandbox has no partner, so the mock rail is opened in every open country.
MOCK_RAIL = "yellowcard"


async def open_mock_rails(db) -> list[str]:
    """Sandbox only (called by ``app.launch sync`` on each deploy): the mock Yellow Card rail is active and live in
    every country open to customers, so test customers can top up. Returns what changed."""
    if not enabled():
        return []
    from sqlalchemy import select

    from app.integrations import yellowcard as yc
    from app.models.platform import Country, PaymentProvider, ProviderCountry

    try:
        if yc.mode() != "mock":  # never open a real provider, even in the sandbox
            return []
    except yc.YellowCardUnavailable:
        return []
    provider = (await db.execute(select(PaymentProvider).where(PaymentProvider.code == MOCK_RAIL))).scalar_one_or_none()
    if provider is None:
        return []
    changes = []
    if provider.status != "active":
        provider.status = "active"
        changes.append(f"{MOCK_RAIL}: active (sandbox mock)")
    rows = (await db.execute(select(ProviderCountry, Country).join(Country, Country.code == ProviderCountry.country_code)
                             .where(ProviderCountry.provider_id == provider.id,
                                    Country.status.in_(("pilot", "live"))))).all()
    for coverage, country in rows:
        if coverage.status != "live":
            coverage.status = "live"
            changes.append(f"{MOCK_RAIL} {country.code}: live (sandbox mock)")
    await db.flush()
    return changes
