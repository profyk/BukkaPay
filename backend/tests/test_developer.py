"""Developer platform: scoped keys, rotation grace, request logs, webhook delivery history, replay, merchant API."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import text, update

from app.db.base import get_session_factory
from app.models.platform import MerchantApiKey
from app.network import outbox

pytestmark = pytest.mark.asyncio

SENT: list[tuple[str, dict, dict]] = []


@pytest.fixture
def fake_receiver(monkeypatch):
    """Merchants' webhook servers, faked: 'https://ok.example/…' answers 200, anything else 500."""
    from app.merchants import webhooks_out

    class _Resp:
        def __init__(self, code):
            self.status_code = code

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, content=b"", headers=None):
            import json

            SENT.append((url, json.loads(content), headers or {}))
            return _Resp(200 if url.startswith("https://ok.example") else 500)

    SENT.clear()
    monkeypatch.setattr(webhooks_out.httpx, "AsyncClient", _Client)
    return SENT


async def _merchant(client, owner) -> str:
    r = await client.post("/api/merchants", json={"businessName": "Dev Shop", "businessType": "online"},
                          headers=owner["headers"])
    return r.json()["id"]


async def _key(client, owner, mid, scopes=None, mode="live"):
    r = await client.post(f"/api/merchants/{mid}/developer/keys", json={"label": "server", "scopes": scopes, "mode": mode},
                          headers=owner["headers"])
    assert r.status_code == 201, r.text
    return r.json()


def _auth(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


async def test_scopes_are_enforced_and_logged(client: AsyncClient, business_user: dict):
    mid = await _merchant(client, business_user)
    k = await _key(client, business_user, mid, scopes=["orders:read"])
    assert k["scopes"] == ["orders:read"] and k["key"].startswith("bkp_")
    assert (await client.get("/api/merchant-api/orders", headers=_auth(k["key"]))).status_code == 200
    r = await client.get("/api/merchant-api/subscriptions", headers=_auth(k["key"]))
    assert r.status_code == 403 and "subscriptions:read" in r.json()["error"]
    assert (await client.post("/api/merchant-api/checkout-links", json={"amount": "10.00"},
                              headers=_auth(k["key"]))).status_code == 403
    assert (await client.get("/api/merchant-api/orders", headers=_auth("bkp_nope_nope"))).status_code == 401
    # Unknown scopes are refused.
    assert (await client.post(f"/api/merchants/{mid}/developer/keys", json={"scopes": ["money:steal"]},
                              headers=business_user["headers"])).status_code == 400

    portal = (await client.get(f"/api/merchants/{mid}/developer", headers=business_user["headers"])).json()
    statuses = sorted(r["status"] for r in portal["usage"]["recent"])
    assert statuses == [200, 403, 403]  # the invalid key isn't tied to a merchant, so it isn't in their log
    assert all("key" in r and "nope" not in (r["key"] or "") for r in portal["usage"]["recent"])


async def test_legacy_keys_keep_checkout_access_only(client: AsyncClient, business_user: dict):
    mid = await _merchant(client, business_user)
    r = await client.post(f"/api/merchants/{mid}/api-keys", json={"label": "old"}, headers=business_user["headers"])
    old = r.json()["key"]
    async with get_session_factory()() as db:  # a key made before scopes existed
        await db.execute(update(MerchantApiKey).where(MerchantApiKey.merchant_id == uuid.UUID(mid)).values(scopes=None))
        await db.commit()
    assert (await client.get("/api/merchant-api/orders", headers=_auth(old))).status_code == 403
    r = await client.post("/api/merchant-api/checkout-links", json={"amount": "10.00"}, headers=_auth(old))
    assert r.status_code in (201, 403, 409), r.text  # checkout scope present (plan/KYB rules may still apply)
    assert "scope" not in r.text


async def test_rotation_grace_and_revocation(client: AsyncClient, business_user: dict):
    mid = await _merchant(client, business_user)
    k = await _key(client, business_user, mid, scopes=["orders:read"])
    r = await client.post(f"/api/merchants/{mid}/developer/keys/{k['id']}/rotate", headers=business_user["headers"])
    new = r.json()
    assert r.status_code == 201 and new["scopes"] == ["orders:read"] and new["key"] != k["key"]
    # Both work during the grace period…
    assert (await client.get("/api/merchant-api/orders", headers=_auth(k["key"]))).status_code == 200
    assert (await client.get("/api/merchant-api/orders", headers=_auth(new["key"]))).status_code == 200
    # …then the old one stops.
    async with get_session_factory()() as db:
        await db.execute(update(MerchantApiKey).where(MerchantApiKey.id == uuid.UUID(k["id"]))
                         .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await db.commit()
    assert (await client.get("/api/merchant-api/orders", headers=_auth(k["key"]))).status_code == 401
    await client.delete(f"/api/merchants/{mid}/api-keys/{new['id']}", headers=business_user["headers"])
    assert (await client.get("/api/merchant-api/orders", headers=_auth(new["key"]))).status_code == 401


async def test_webhook_deliveries_history_dead_letter_and_replay(client: AsyncClient, admin: dict, business_user: dict,
                                                                 other_business_user: dict, fake_receiver):
    mid = await _merchant(client, business_user)
    good = (await client.post(f"/api/merchants/{mid}/webhooks", json={"url": "https://ok.example/hooks"},
                              headers=business_user["headers"])).json()
    bad = (await client.post(f"/api/merchants/{mid}/webhooks", json={"url": "https://down.example/hooks"},
                             headers=business_user["headers"])).json()
    r = await client.post(f"/api/merchants/{mid}/developer/webhooks/{good['id']}/test", headers=business_user["headers"])
    assert r.status_code == 201
    await client.post(f"/api/merchants/{mid}/developer/webhooks/{bad['id']}/test", headers=business_user["headers"])
    await outbox.process_due(get_session_factory(), limit=50)

    hist = (await client.get(f"/api/merchants/{mid}/developer/deliveries", headers=business_user["headers"])).json()
    by_url = {d["url"]: d for d in hist}
    assert by_url["https://ok.example/hooks"]["status"] == "succeeded"
    failing = by_url["https://down.example/hooks"]
    assert failing["status"] == "pending" and failing["attempts"] == 1 and failing["lastStatusCode"] == 500
    # Signed, with the event id in the body.
    url, body, headers = next(s for s in fake_receiver if s[0].startswith("https://ok.example"))
    assert body["type"] == "ping" and headers["X-BukkaPay-Signature"].startswith("t=")

    # The last retry fails: dead letter.
    await _sql("UPDATE outbox_events SET attempts = 9, available_at = now() - interval '1 minute' WHERE status = 'pending'")
    await outbox.process_due(get_session_factory(), limit=50)
    dead = next(d for d in (await client.get(f"/api/merchants/{mid}/developer/deliveries",
                                             params={"status": "failed"}, headers=business_user["headers"])).json())
    assert dead["eventId"] == failing["eventId"]

    # Replay: a new delivery with the same event id. Another business can't; an admin can.
    other_mid = await _merchant(client, other_business_user)
    assert (await client.post(f"/api/merchants/{other_mid}/developer/deliveries/{dead['id']}/replay",
                              headers=other_business_user["headers"])).status_code == 404
    r = await client.post(f"/api/merchants/{mid}/developer/deliveries/{dead['id']}/replay", headers=business_user["headers"])
    assert r.status_code == 201 and r.json()["eventId"] == dead["eventId"] and r.json()["replayOf"] == dead["id"]
    r = await client.post(f"/api/admin/developer/deliveries/{dead['id']}/replay", headers=admin["headers"])
    assert r.status_code == 201 and r.json()["replayedBy"].startswith("admin:")
    admin_view = (await client.get("/api/admin/developer/deliveries", params={"merchantId": mid},
                                   headers=admin["headers"])).json()
    assert len(admin_view) >= 4


async def test_merchant_api_isolation_and_subscription_sessions(client: AsyncClient, business_user: dict,
                                                                other_business_user: dict):
    mid = await _merchant(client, business_user)
    other_mid = await _merchant(client, other_business_user)
    mine = await _key(client, business_user, mid, scopes=["orders:read", "checkout:write", "subscriptions:read"])
    theirs = await _key(client, other_business_user, other_mid, scopes=["orders:read"])
    fake = str(uuid.uuid4())
    assert (await client.get(f"/api/merchant-api/orders/{fake}", headers=_auth(mine["key"]))).status_code == 404
    assert (await client.post("/api/merchant-api/subscription-sessions", json={"planId": fake},
                              headers=_auth(mine["key"]))).status_code == 404
    assert (await client.get("/api/merchant-api/orders", headers=_auth(theirs["key"]))).json() == []
    assert (await client.get("/api/merchant-api/invoices", headers=_auth(mine["key"]))).json() == []


async def test_test_keys_only_outside_production(client: AsyncClient, business_user: dict, monkeypatch):
    mid = await _merchant(client, business_user)
    k = await _key(client, business_user, mid, scopes=["orders:read"], mode="test")
    assert k["mode"] == "test"
    from app.developer import service as dev

    class _Prod:
        is_production = True

    monkeypatch.setattr(dev, "get_settings", lambda: _Prod())
    assert (await client.get("/api/merchant-api/orders", headers=_auth(k["key"]))).status_code == 401
    assert (await client.post(f"/api/merchants/{mid}/developer/keys", json={"mode": "test"},
                              headers=business_user["headers"])).status_code == 403


async def _sql(stmt: str) -> None:
    async with get_session_factory()() as db:
        await db.execute(text(stmt))
        await db.commit()
