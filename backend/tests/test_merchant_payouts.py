"""Merchant payouts through Yellow Card (Stitch replaced): bank list, withdraw, settle, return."""

import json
from decimal import Decimal

from httpx import AsyncClient

from app.integrations import yellowcard as yc
from tests.conftest import TEST_PIN
from tests.test_ledger import assert_ledger_consistent
from tests.test_merchant import _approve_kyb
from tests.test_yellowcard import yc_live  # noqa: F401  (fixture)


async def _merchant_with_sales(client: AsyncClient, owner: dict, payer: dict) -> str:
    r = await client.post("/api/merchants", json={"businessName": "YC Payout Co", "businessType": "retail"},
                          headers=owner["headers"])
    mid = r.json()["id"]
    await _approve_kyb(mid)
    paid = await client.post(f"/api/merchant-pay/{mid}", json={"amount": "300.00", "pin": TEST_PIN},
                             headers=payer["headers"])
    assert paid.status_code == 201, paid.text
    return mid


async def _hook(client: AsyncClient, reference: str, status: str) -> dict:
    raw = json.dumps(yc.webhook_payload(provider_id="yc_" + reference, sequence_id=reference, kind="SEND",
                                        status=status, amount_usd=Decimal("5.50"),
                                        local_amount=Decimal("100.00"))).encode()
    r = await client.post("/webhooks/yellowcard", content=raw, headers={"X-YC-Signature": yc.sign_webhook(raw)})
    assert r.status_code == 200, r.text
    return r.json()


async def test_merchant_payout_via_yellowcard_settles_once(client: AsyncClient, business_user: dict,
                                                           funded_user: dict, yc_live):  # noqa: F811
    owner = business_user
    mid = await _merchant_with_sales(client, owner, funded_user)
    banks = (await client.get("/api/merchants/banks", params={"merchantId": mid}, headers=owner["headers"])).json()
    fnb = next(b for b in banks if b["name"] == "FNB")
    assert fnb["id"].startswith("mock-za-")
    r = await client.patch(f"/api/merchants/{mid}/banking", json={
        "bankId": fnb["id"], "accountHolder": "Owner", "accountNumber": "62012345678", "accountType": "business",
        "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 200, r.text
    r = await client.post(f"/api/merchants/{mid}/withdraw", json={"pin": TEST_PIN, "amount": "100.00",
                                                                  "currency": "ZAR"}, headers=owner["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    ref = body["reference"]
    assert ref.startswith("MWD-") and Decimal(body["newBalance"]) == Decimal("297.00") - 100 - Decimal(body["fee"])
    await _hook(client, ref, "complete")
    again = await _hook(client, ref, "complete")  # replay: no double settlement
    assert again["status"] in ("duplicate", "processed")
    txns = (await client.get(f"/api/merchants/{mid}/transactions", headers=owner["headers"])).json()
    assert any(t.get("reference") == ref and t["status"] == "completed" for t in txns)
    await assert_ledger_consistent()


async def test_failed_merchant_payout_returns_the_money(client: AsyncClient, business_user: dict,
                                                       funded_user: dict, yc_live):  # noqa: F811
    owner = business_user
    mid = await _merchant_with_sales(client, owner, funded_user)
    banks = (await client.get("/api/merchants/banks", params={"merchantId": mid}, headers=owner["headers"])).json()
    await client.patch(f"/api/merchants/{mid}/banking", json={
        "bankId": banks[0]["id"], "accountHolder": "Owner", "accountNumber": "62012345678",
        "accountType": "business", "pin": TEST_PIN}, headers=owner["headers"])
    before = Decimal((await client.get(f"/api/merchants/{mid}", headers=owner["headers"])).json()["walletBalance"])
    r = await client.post(f"/api/merchants/{mid}/withdraw", json={"pin": TEST_PIN, "amount": "100.00",
                                                                  "currency": "ZAR"}, headers=owner["headers"])
    ref = r.json()["reference"]
    await _hook(client, ref, "failed")
    after = Decimal((await client.get(f"/api/merchants/{mid}", headers=owner["headers"])).json()["walletBalance"])
    assert after == before
    await assert_ledger_consistent()
