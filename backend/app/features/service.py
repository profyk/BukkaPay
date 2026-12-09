"""Feature availability, decided on the server for each person.

`evaluate(db, user, key, platform)` answers one of:

    available                   usable now
    coming_soon                 announced, not usable
    temporarily_unavailable     switched off for maintenance / an incident
    verification_required       needs a higher KYC level first
    not_available_in_country    not offered where the customer lives (or for their currencies)
    not_available_on_platform   e.g. in-app digital purchases on iOS (store rules)
    not_available               disabled, or not for this kind of account: hidden

Every route of a flagged feature calls `require(...)`; the Explore Features
screen is built from `explore(...)`. Hiding a button in an app is never the
control.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.features import FeatureFlag
from app.models.user import User

PLATFORMS = ("web", "ios", "android")

MESSAGES = {
    "coming_soon": "Coming soon.",
    "temporarily_unavailable": "Temporarily unavailable. Please try again later.",
    "verification_required": "Verify your identity to use this.",
    "not_available_in_country": "Not available in your country yet.",
    # Neutral on purpose: app-store rules forbid steering iOS users to an outside purchase page.
    "not_available_on_platform": "Purchases aren't available in this app.",
    "not_available": "Not available.",
}


@dataclass
class Availability:
    key: str
    status: str
    message: str | None = None

    @property
    def available(self) -> bool:
        return self.status == "available"


def platform_of(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    return v if v in PLATFORMS else None


async def _currencies(db: AsyncSession, user: User) -> set[str]:
    from app.models.wallet import WalletCard

    rows = await db.execute(select(WalletCard.currency).where(WalletCard.user_id == user.id))
    return {c for (c,) in rows.all() if c}


def _judge(flag: FeatureFlag | None, user: User | None, platform: str | None, held: set[str]) -> tuple[str, str | None]:
    if flag is None or flag.status == "disabled":
        return "not_available", None
    if flag.account_types and (user is None or user.account_type not in flag.account_types):
        return "not_available", None
    if flag.status == "coming_soon":
        return "coming_soon", flag.message
    if flag.status == "maintenance":
        return "temporarily_unavailable", flag.message
    if user is not None:
        if flag.countries and (user.residence_country or "").upper() not in {c.upper() for c in flag.countries}:
            return "not_available_in_country", flag.message
        if flag.currencies and not ({c.upper() for c in flag.currencies} & held):
            return "not_available_in_country", flag.message
        if (user.kyc_level or 0) < (flag.min_kyc_level or 0):
            return "verification_required", None
    # Platform rules only apply when the client says which platform it is; an unknown
    # client (e.g. a server integration) is treated as web.
    if flag.platforms and (platform or "web") not in flag.platforms:
        return "not_available_on_platform", flag.message
    return "available", None


async def evaluate(db: AsyncSession, user: User | None, key: str, platform: str | None = None) -> Availability:
    flag = await db.get(FeatureFlag, key)
    held = await _currencies(db, user) if (user is not None and flag is not None and flag.currencies) else set()
    status, custom = _judge(flag, user, platform_of(platform), held)
    return Availability(key, status, custom or MESSAGES.get(status))


async def require(db: AsyncSession, user: User | None, key: str, platform: str | None = None) -> None:
    """Refuse the request unless the feature is available to this person here."""
    a = await evaluate(db, user, key, platform)
    if not a.available:
        code = 403 if a.status in ("verification_required", "not_available_in_country",
                                   "not_available_on_platform", "not_available") else 503
        raise ApiError(a.message or "Not available.", status_code=code)


async def require_user(db: AsyncSession, user_id, key: str, platform: str | None = None) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    await require(db, user, key, platform)
    return user


# ─── Explore Features (customer app) ────────────────────────────────────────

# The directory the app shows. Routes are app routes that exist in the customer app;
# each card's availability comes from its flag (or "available" for core features).
EXPLORE: list[dict] = [
    {"section": "Shop & discover", "cards": [
        {"key": "marketplace", "title": "Digital Marketplace", "icon": "storefront-outline",
         "description": "Discover and buy software, AI tools, hosting, courses and other digital services.",
         "route": "/(screens)/marketplace"},
    ]},
    {"section": "Manage your services", "cards": [
        {"key": "subscriptions", "title": "My Subscriptions", "icon": "repeat-outline",
         "description": "Your subscriptions, renewals, invoices and recurring payments in one place.",
         "route": "/(screens)/subscriptions"},
    ]},
    {"section": "Payments & finance", "cards": [
        {"key": "global_payments", "title": "Global Payments", "icon": "globe-outline",
         "description": "Send money across borders where BukkaPay's approved partners support it.",
         "route": "/(screens)/send-abroad"},
        {"key": "wallet.move", "title": "Move LB ⇄ IB", "icon": "swap-horizontal-outline",
         "description": "Move money between your local and USD wallets.", "route": "/(screens)/swap"},
        {"key": "trade.supplier_payments", "title": "Pay a Supplier", "icon": "briefcase-outline",
         "description": "Trade invoices with escrow if you want it.", "route": "/(screens)/pay-supplier"},
        {"key": "agents.cash", "title": "Cash Agents", "icon": "cash-outline",
         "description": "Deposit or withdraw cash at local shops.", "route": "/(screens)/cash-agents"},
    ]},
    {"section": "Cards", "cards": [
        {"key": "cards.virtual", "title": "My Cards", "icon": "card-outline",
         "description": "Manage your BukkaPay card: freeze, limits and which wallet pays.", "route": "/(tabs)/wallet"},
    ]},
    {"section": "Payment tools", "cards": [
        {"key": "autopays", "title": "Autopays", "icon": "repeat-outline",
         "description": "Rent, school fees, allowances — set once, paid on time.", "route": "/(screens)/autopays"},
        {"key": "payment_links", "title": "Payment Links", "icon": "link-outline",
         "description": "Request money with a link anyone can pay.", "route": "/(screens)/payment-links"},
        {"key": "wallet.qr_pay", "title": "Scan to Pay", "icon": "qr-code-outline",
         "description": "Pay a shop's BukkaPay QR code.", "route": "/(tabs)/scan"},
        {"key": "contributions", "title": "Contributions", "icon": "people-outline",
         "description": "Group savings and shared payments.", "route": "/(screens)/contributions"},
        {"key": "travel", "title": "Travel", "icon": "airplane-outline",
         "description": "Book flights and pay from your wallet.", "route": "/(screens)/travel"},
    ]},
]


async def explore(db: AsyncSession, user: User, platform: str | None) -> list[dict]:
    flags = {f.key: f for f in (await db.execute(select(FeatureFlag))).scalars().all()}
    held = await _currencies(db, user) if any(f.currencies for f in flags.values()) else set()
    out = []
    for section in EXPLORE:
        cards = []
        for card in section["cards"]:
            if card["key"] is None:
                status, message = "available", None
            else:
                status, custom = _judge(flags.get(card["key"]), user, platform_of(platform), held)
                message = custom or MESSAGES.get(status)
            if status == "not_available":
                continue  # disabled features are not shown at all
            cards.append({**card, "status": status, "message": message if status != "available" else None})
        if cards:
            out.append({"title": section["section"], "cards": cards})
    return out


# ─── Admin ──────────────────────────────────────────────────────────────────


def present(flag: FeatureFlag) -> dict:
    return {
        "key": flag.key, "title": flag.title, "description": flag.description, "category": flag.category,
        "status": flag.status, "minKycLevel": flag.min_kyc_level, "accountTypes": flag.account_types or [],
        "countries": flag.countries or [], "currencies": flag.currencies or [], "platforms": flag.platforms or [],
        "message": flag.message, "dependencyNote": flag.dependency_note,
        "updatedAt": flag.updated_at.isoformat() if flag.updated_at else None,
    }


def _codes(values, *, length: int, what: str) -> list[str]:
    out = []
    for v in values or []:
        s = str(v).strip().upper()
        if len(s) != length or not s.isalpha():
            raise ApiError(f"Invalid {what}: {v}")
        out.append(s)
    return sorted(set(out))


async def update(db: AsyncSession, key: str, changes: dict, admin_id=None) -> FeatureFlag:
    from app.models.features import FEATURE_STATUSES

    flag = await db.get(FeatureFlag, key)
    if flag is None:
        raise ApiError("Feature not found", status_code=404)
    if "status" in changes and changes["status"] is not None:
        if changes["status"] not in FEATURE_STATUSES:
            raise ApiError("Status must be live, coming_soon, maintenance or disabled")
        flag.status = changes["status"]
    if changes.get("min_kyc_level") is not None:
        level = int(changes["min_kyc_level"])
        if not 0 <= level <= 3:
            raise ApiError("KYC level must be 0–3")
        flag.min_kyc_level = level
    if changes.get("countries") is not None:
        flag.countries = _codes(changes["countries"], length=2, what="country")
    if changes.get("currencies") is not None:
        flag.currencies = _codes(changes["currencies"], length=3, what="currency")
    if changes.get("platforms") is not None:
        bad = [p for p in changes["platforms"] if p not in PLATFORMS]
        if bad:
            raise ApiError("Platforms are web, ios and android")
        flag.platforms = sorted(set(changes["platforms"]))
    if changes.get("account_types") is not None:
        bad = [a for a in changes["account_types"] if a not in ("personal", "business")]
        if bad:
            raise ApiError("Account types are personal and business")
        flag.account_types = sorted(set(changes["account_types"]))
    if "message" in changes:
        flag.message = (changes["message"] or "").strip()[:300] or None
    flag.updated_by = admin_id
    await db.flush()
    from app.features import gate

    gate.invalidate()  # this process applies the change at once; others within the gate's few-second cache
    return flag
