"""Every BukkaPay feature can be paused or switched off in Admin → Features & providers, and the server enforces it:
new actions are refused with a clear message, reading history still works, admin routes are never gated, and turning
it back on works at once."""
import uuid

from httpx import AsyncClient

from app.features import catalogue, gate
from tests.conftest import TEST_PIN, fund_card
from tests.test_network import signup


def test_catalogue_gates_are_valid_and_unique():
    keys = [f["key"] for f in catalogue.SEED]
    assert len(keys) == len(set(keys)), "duplicate feature keys"
    assert gate.GATES, "no feature gates"
    assert gate.feature_for("/api/transfer") == "wallet.send"
    assert gate.feature_for("/api/v1/pos/transactions") == "pos.merchant"
    assert gate.feature_for("/api/pos/pay") == "pos.customer"
    assert gate.feature_for(f"/api/merchants/{uuid.uuid4()}/qr") == "merchant.collect"
    assert gate.feature_for("/api/payment-links/abc/pay-wallet") == "payment_links"
    assert gate.feature_for("/api/payment-links/abc/save") is None  # saving a link isn't a money action
    for path in ("/api/admin/feature-flags/x", "/api/webhooks/rain/refund", "/api/auth/login", "/api/upload"):
        assert gate.feature_for(path) is None, path


async def _set(client, admin, key, status):
    r = await client.patch(f"/api/admin/feature-flags/{key}", json={"status": status}, headers=admin["headers"])
    assert r.status_code == 200, r.text


async def test_switching_a_feature_off_blocks_new_actions_only(client: AsyncClient, admin: dict):
    me, friend = await signup(client), await signup(client)
    await fund_card(me["card_id"], "200.00")

    def send():
        return client.post("/api/transfer", json={"fromCardId": me["card_id"], "toUserId": friend["user"]["walletId"],
                                                  "amount": "20.00", "pin": TEST_PIN},
                           headers={**me["headers"], "Idempotency-Key": uuid.uuid4().hex})

    assert (await send()).status_code in (200, 201)
    await _set(client, admin, "wallet.send", "maintenance")
    r = await send()
    assert r.status_code == 503 and r.json()["code"] == "feature_unavailable" and "paused" in r.json()["error"]
    assert (await client.get("/api/transactions", headers=me["headers"])).status_code == 200  # history still there
    assert (await client.get("/api/admin/feature-flags", headers=admin["headers"])).status_code == 200

    r = await client.patch("/api/admin/feature-flags/wallet.send", json={"status": "disabled", "message": "Back on Monday"},
                           headers=admin["headers"])
    assert r.status_code == 200
    r = await send()
    assert r.status_code == 503 and r.json()["error"] == "Back on Monday"  # the admin's own message

    await client.patch("/api/admin/feature-flags/wallet.send", json={"status": "live", "message": ""}, headers=admin["headers"])
    assert (await send()).status_code in (200, 201)


async def test_admin_feature_list_includes_every_core_feature(client: AsyncClient, admin: dict):
    flags = (await client.get("/api/admin/feature-flags", headers=admin["headers"])).json()
    listed = {f["key"] for f in flags}
    assert {f["key"] for f in catalogue.CORE} <= listed
    assert len(listed) >= 35
