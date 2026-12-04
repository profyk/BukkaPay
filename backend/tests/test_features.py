"""Feature flags: server-side availability per status, KYC level, account type, country, currency and platform."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.db.base import get_session_factory
from app.models.user import User
from tests.test_network import named_admin

pytestmark = pytest.mark.asyncio


async def _kyc(user: dict, level: int) -> None:
    async with get_session_factory()() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(user["user"]["id"])).values(kyc_level=level))
        await db.commit()


def _cards(body: dict) -> dict:
    return {c["title"]: c for s in body["sections"] for c in s["cards"]}


async def _avail(client, user, key, platform=None) -> dict:
    headers = {**user["headers"], **({"X-Client-Platform": platform} if platform else {})}
    r = await client.get(f"/api/features/{key}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def test_explore_shows_real_statuses(client: AsyncClient, user: dict):
    body = (await client.get("/api/features/explore", headers=user["headers"])).json()
    cards = _cards(body)
    assert cards["Digital Marketplace"]["status"] == "coming_soon"
    assert cards["My Subscriptions"]["status"] == "coming_soon"
    assert cards["Global Payments"]["status"] == "verification_required"  # KYC level 2 needed
    assert cards["My Cards"]["status"] == "available" and cards["My Cards"]["route"] == "/(tabs)/wallet"
    assert cards["Digital Marketplace"]["message"]
    await _kyc(user, 2)
    cards = _cards((await client.get("/api/features/explore", headers=user["headers"])).json())
    assert cards["Global Payments"]["status"] == "available" and cards["Global Payments"]["message"] is None


async def test_admin_turns_a_feature_on_and_platform_rules_apply(client: AsyncClient, admin: dict, user: dict):
    h = admin["headers"]
    flags = {f["key"]: f for f in (await client.get("/api/admin/feature-flags", headers=h)).json()}
    assert flags["subscriptions.card_payments"]["status"] == "disabled"
    assert "Rain" in flags["subscriptions.card_payments"]["dependencyNote"]

    r = await client.patch("/api/admin/feature-flags/marketplace", json={"status": "live"}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "live"
    assert (await _avail(client, user, "marketplace"))["available"] is True
    # Checkout: web only until the store rules are reviewed.
    assert (await _avail(client, user, "marketplace.checkout", "web"))["available"] is True
    ios = await _avail(client, user, "marketplace.checkout", "ios")
    assert ios["status"] == "not_available_on_platform" and "app.bukkapay.com" not in ios["message"]
    assert (await _avail(client, user, "marketplace.checkout"))["available"] is True  # unknown client = web


async def test_country_currency_and_account_type_rules(client: AsyncClient, admin: dict, user: dict):
    h = admin["headers"]
    await client.patch("/api/admin/feature-flags/marketplace", json={"status": "live", "countries": ["bw"]}, headers=h)
    assert (await _avail(client, user, "marketplace"))["status"] == "not_available_in_country"  # user is ZA
    await client.patch("/api/admin/feature-flags/marketplace", json={"countries": [], "currencies": ["XOF"]}, headers=h)
    assert (await _avail(client, user, "marketplace"))["status"] == "not_available_in_country"  # holds no XOF
    await client.patch("/api/admin/feature-flags/marketplace", json={"currencies": ["USD"]}, headers=h)
    assert (await _avail(client, user, "marketplace"))["available"] is True
    # Business-only features don't exist for personal accounts.
    assert (await _avail(client, user, "developer_api"))["status"] == "not_available"
    # Maintenance.
    await client.patch("/api/admin/feature-flags/marketplace", json={"status": "maintenance", "message": "Back at 6pm"},
                       headers=h)
    a = await _avail(client, user, "marketplace")
    assert a["status"] == "temporarily_unavailable" and a["message"] == "Back at 6pm"
    # Disabled features vanish from Explore.
    await client.patch("/api/admin/feature-flags/marketplace", json={"status": "disabled"}, headers=h)
    assert "Digital Marketplace" not in _cards((await client.get("/api/features/explore", headers=user["headers"])).json())


async def test_validation_and_permissions(client: AsyncClient, admin: dict, user: dict):
    h = admin["headers"]
    assert (await client.patch("/api/admin/feature-flags/marketplace", json={"status": "on"}, headers=h)).status_code == 400
    assert (await client.patch("/api/admin/feature-flags/marketplace", json={"platforms": ["windows"]},
                               headers=h)).status_code == 400
    assert (await client.patch("/api/admin/feature-flags/marketplace", json={"countries": ["ZAF"]},
                               headers=h)).status_code == 400
    assert (await client.patch("/api/admin/feature-flags/nope", json={"status": "live"}, headers=h)).status_code == 404
    support = await named_admin(client, admin, "customer_support")
    assert (await client.patch("/api/admin/feature-flags/marketplace", json={"status": "live"},
                               headers=support["headers"])).status_code == 403
    # Customers can't reach the admin API at all.
    assert (await client.get("/api/admin/feature-flags", headers=user["headers"])).status_code in (401, 403)


async def test_feature_change_is_dangerous_and_audited():
    from app.governance.danger import DANGEROUS

    assert ("PATCH", "/feature-flags/{key}") in DANGEROUS


async def test_require_refuses_on_the_server(client: AsyncClient, user: dict):
    from app.core.errors import ApiError
    from app.features import service as features

    async with get_session_factory()() as db:
        u = await db.get(User, uuid.UUID(user["user"]["id"]))
        with pytest.raises(ApiError) as e:
            await features.require(db, u, "subscriptions.card_payments")
        assert e.value.status_code == 403
        with pytest.raises(ApiError) as e:
            await features.require(db, u, "marketplace")  # coming soon
        assert e.value.status_code == 503
