"""BukkaPay POS Connect: merchant-presented dynamic QR end to end — integration approval, stores and tills, the
merchant POS API (idempotency, QR, status, cancel, refunds), the customer scan / review / pay, FX disclosure,
single payment under concurrency, expiry, tampering, webhooks and the admin overview (app.pos)."""
import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.base import get_session_factory
from app.models.developer import WebhookDelivery
from app.models.ledger import JournalEntry
from app.models.wallet import WalletCard
from app.network import outbox
from tests.conftest import TEST_PIN, fund_card, signup_business
from tests.test_developer import _auth, _key, fake_receiver  # noqa: F401
from tests.test_network import signup
from tests.test_trade import _rate

API = "/api/v1/pos"


async def _sql(q: str, **kw) -> None:
    async with get_session_factory()() as db:
        await db.execute(text(q), kw)
        await db.commit()


async def _merchant(client: AsyncClient, admin: dict, *, approve: bool = True) -> tuple[dict, str, str]:
    owner = await signup_business(client, "Mzansi Supermarket")
    r = await client.post("/api/merchants", json={"businessName": "Mzansi Supermarket", "businessType": "retail"},
                          headers=owner["headers"])
    mid = r.json()["id"]
    assert (await client.post(f"/api/merchants/{mid}/pos/apply", json={"posVendor": "In-house"},
                              headers=owner["headers"])).status_code == 409  # KYB first
    await _sql("UPDATE merchants SET kyb_status='approved' WHERE id=:id", id=mid)
    r = await client.post(f"/api/merchants/{mid}/pos/apply", json={"posVendor": "In-house", "currencies": ["ZAR"]},
                          headers=owner["headers"])
    assert r.status_code == 201 and r.json()["status"] == "pending_approval", r.text
    st = (await client.post(f"/api/merchants/{mid}/pos/stores", json={"code": "JHB-001", "name": "Braamfontein",
                            "city": "Johannesburg"}, headers=owner["headers"])).json()
    await client.post(f"/api/merchants/{mid}/pos/stores/{st['id']}/terminals", json={"code": "TILL-07", "label": "Till 7"},
                      headers=owner["headers"])
    key = (await _key(client, owner, mid, scopes=["pos:read", "pos:write", "pos:refund"]))["key"]
    if approve:
        integ = (await client.get(f"/api/merchants/{mid}/pos", headers=owner["headers"])).json()["integration"]
        r = await client.patch(f"/api/admin/pos/integrations/{integ['id']}", json={"status": "active"},
                               headers=admin["headers"])
        assert r.status_code == 200, r.text
    return owner, mid, key


def _checkout(amount: str = "149.99", ref: str = "SALE-1001", **over) -> dict:
    return {"storeId": "JHB-001", "terminalId": "TILL-07", "merchantReference": ref, "amount": amount, "currency": "ZAR",
            "description": "Groceries", "basketReference": "BSK-1", "timestamp": datetime.now(UTC).isoformat(), **over}


async def _create(client, key, body=None, idem=None):
    return await client.post(f"{API}/transactions", json=body or _checkout(),
                             headers={**_auth(key), "Idempotency-Key": idem or uuid.uuid4().hex})


async def _customer(client: AsyncClient, zar: str = "1000.00") -> dict:
    u = await signup(client, "ZA", kyc_level=2)
    async with get_session_factory()() as db:
        cards = (await db.execute(select(WalletCard).where(WalletCard.user_id == uuid.UUID(u["user"]["id"])))).scalars().all()
    u["zar"] = str(next(c.id for c in cards if c.currency == "ZAR"))
    u["usd"] = str(next(c.id for c in cards if c.currency == "USD"))
    if Decimal(zar) > 0:
        await fund_card(u["zar"], zar)
    return u


async def _pay(client, u, tx_id, card, expected=None):
    return await client.post("/api/pos/pay", json={"transactionId": tx_id, "cardId": card, "pin": TEST_PIN,
                                                   "expectedDebit": expected}, headers=u["headers"])


async def test_merchant_presented_qr_payment_end_to_end(client: AsyncClient, admin: dict, fake_receiver):  # noqa: F811
    owner, mid, key = await _merchant(client, admin)
    await client.post(f"/api/merchants/{mid}/webhooks", json={"url": "https://ok.example/pos", "events": []},
                      headers=owner["headers"])
    idem, body = uuid.uuid4().hex, _checkout()
    r = await _create(client, key, body=body, idem=idem)
    assert r.status_code == 201 and r.json()["status"] == "qr_generated", r.text
    tx = r.json()
    assert tx["qrPayload"].startswith("bukkapay:pos:v1:pos_") and tx["storeId"] == "JHB-001"
    assert "149.99" not in tx["qrPayload"]  # the code carries no amount: it can't be edited
    again = await _create(client, key, body=body, idem=idem)  # a POS retry: same key, same request
    assert again.json()["transactionId"] == tx["transactionId"]  # idempotent replay
    clash = await _create(client, key, body=_checkout(amount="1.00"), idem=idem)
    assert clash.status_code in (409, 422)  # same key, different request: refused (idempotency layer / service)

    u = await _customer(client)
    scan = await client.post("/api/pos/scan", json={"payload": tx["qrPayload"]}, headers=u["headers"])
    assert scan.status_code == 200, scan.text
    s = scan.json()
    assert s["merchantName"] == "Mzansi Supermarket" and s["storeName"] == "Braamfontein" and s["amount"] == "149.99"
    zar = next(o for o in s["options"] if o["cardId"] == u["zar"])
    assert zar["eligible"] and zar["debitAmount"] == "149.99" and zar["rate"] is None
    usd = next(o for o in s["options"] if o["cardId"] == u["usd"])
    assert usd["eligible"] is False  # nothing in the USD wallet
    assert (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).json()["status"] == "pending_customer"

    paid = await _pay(client, u, tx["transactionId"], u["zar"], "149.99")
    assert paid.status_code == 200 and paid.json()["status"] == "successful", paid.text
    assert (await _pay(client, u, tx["transactionId"], u["zar"])).json()["status"] == "successful"  # repeat tap: no 2nd debit
    other = await _customer(client)
    assert (await _pay(client, other, tx["transactionId"], other["zar"])).status_code == 409
    status = (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).json()
    assert status["status"] == "successful" and status["netAmount"] == "149.99" and status["settlementReference"]
    async with get_session_factory()() as db:
        n = (await db.execute(select(JournalEntry).where(JournalEntry.kind == "pos_payment",
                                                         JournalEntry.details["pos_session"].astext == tx["transactionId"]))).scalars().all()
        assert len(n) == 1
        events = {d.event_type for d in (await db.execute(select(WebhookDelivery).where(
            WebhookDelivery.merchant_id == uuid.UUID(mid)))).scalars()}
    assert {"pos.payment.pending", "pos.payment.succeeded"} <= events
    await outbox.process_due(get_session_factory(), limit=50)
    sent = [body for url, body, headers in fake_receiver if body.get("type") == "pos.payment.succeeded"]
    assert sent and sent[0]["data"]["transactionId"] == tx["transactionId"]
    assert any("X-BukkaPay-Signature" in h or "x-bukkapay-signature" in {k.lower() for k in h} for _, _, h in fake_receiver)


async def test_concurrent_taps_debit_once(client: AsyncClient, admin: dict):
    _owner, _mid, key = await _merchant(client, admin)
    tx = (await _create(client, key, body=_checkout(amount="100.00", ref="SALE-C"))).json()
    u = await _customer(client, zar="150.00")
    await client.post("/api/pos/scan", json={"payload": tx["qrPayload"]}, headers=u["headers"])
    results = await asyncio.gather(*[_pay(client, u, tx["transactionId"], u["zar"]) for _ in range(3)])
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    async with get_session_factory()() as db:
        card = await db.get(WalletCard, uuid.UUID(u["zar"]))
        assert card.balance == Decimal("50.00")  # one debit of 100.00


async def test_tampered_expired_and_cancelled_codes(client: AsyncClient, admin: dict):
    _owner, _mid, key = await _merchant(client, admin)
    u = await _customer(client)
    tx = (await _create(client, key, body=_checkout(ref="SALE-T"))).json()
    forged = tx["qrPayload"][:-4] + "abcd"
    assert (await client.post("/api/pos/scan", json={"payload": forged}, headers=u["headers"])).status_code == 400
    assert (await client.post("/api/pos/scan", json={"payload": "bukkapay://pay/BKP123"}, headers=u["headers"])).status_code == 400
    await _sql("UPDATE pos_payment_sessions SET expires_at = now() - interval '1 second' WHERE reference = :r",
               r=tx["transactionId"])
    r = await client.post("/api/pos/scan", json={"payload": tx["qrPayload"]}, headers=u["headers"])
    assert r.status_code == 409 and "expired" in r.json()["error"]
    assert (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).json()["status"] == "expired"
    assert (await client.post(f"{API}/transactions/{tx['transactionId']}/qr", headers=_auth(key))).status_code == 409

    tx2 = (await _create(client, key, body=_checkout(ref="SALE-X"))).json()
    r = await client.post(f"{API}/transactions/{tx2['transactionId']}/cancel", headers=_auth(key))
    assert r.json()["status"] == "cancelled"
    assert (await _pay(client, u, tx2["transactionId"], u["zar"])).status_code == 409


async def test_insufficient_funds_and_fx_disclosure(client: AsyncClient, admin: dict):
    _owner, _mid, key = await _merchant(client, admin)
    poor = await _customer(client, zar="10.00")
    tx = (await _create(client, key, body=_checkout(amount="50.00", ref="SALE-P"))).json()
    s = (await client.post("/api/pos/scan", json={"payload": tx["qrPayload"]}, headers=poor["headers"])).json()
    assert next(o for o in s["options"] if o["cardId"] == poor["zar"])["reason"] == "Not enough balance in this wallet"
    r = await _pay(client, poor, tx["transactionId"], poor["zar"])
    assert r.status_code == 409
    async with get_session_factory()() as db:
        assert (await db.get(WalletCard, uuid.UUID(poor["zar"]))).balance == Decimal("10.00")

    await _rate("USD", "ZAR", "18.000000", spread_pct="1.00")
    rich = await _customer(client, zar="0")
    await fund_card(rich["usd"], "100.00")
    s = (await client.post("/api/pos/scan", json={"payload": tx["qrPayload"]}, headers=rich["headers"])).json()
    usd = next(o for o in s["options"] if o["cardId"] == rich["usd"])
    assert usd["eligible"] and usd["rate"] and Decimal(usd["debitAmount"]) > Decimal("2.77")  # 50 / 18 + spread
    assert (await _pay(client, rich, tx["transactionId"], rich["usd"], expected="0.01")).status_code == 409
    paid = await _pay(client, rich, tx["transactionId"], rich["usd"], expected=usd["debitAmount"])
    assert paid.json()["status"] == "successful" and paid.json()["debitCurrency"] == "USD"


async def test_refunds_partial_full_and_idempotent(client: AsyncClient, admin: dict):
    _owner, _mid, key = await _merchant(client, admin)
    u = await _customer(client)
    tx = (await _create(client, key, body=_checkout(amount="200.00", ref="SALE-R"))).json()
    await _pay(client, u, tx["transactionId"], u["zar"])
    idem = uuid.uuid4().hex
    r = await client.post(f"{API}/refunds", json={"transactionId": tx["transactionId"], "amount": "50.00", "reason": "Damaged"},
                          headers={**_auth(key), "Idempotency-Key": idem})
    assert r.status_code == 201 and r.json()["status"] == "successful", r.text
    again = await client.post(f"{API}/refunds", json={"transactionId": tx["transactionId"], "amount": "50.00",
                              "reason": "Damaged"}, headers={**_auth(key), "Idempotency-Key": idem})
    assert again.json()["refundId"] == r.json()["refundId"]
    too_much = await client.post(f"{API}/refunds", json={"transactionId": tx["transactionId"], "amount": "151.00"},
                                 headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert too_much.status_code == 422
    rest = await client.post(f"{API}/refunds", json={"transactionId": tx["transactionId"]},
                             headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert rest.json()["amount"] == "150.00"
    status = (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).json()
    assert status["status"] == "refunded" and status["refundedAmount"] == "200.00"
    async with get_session_factory()() as db:
        assert (await db.get(WalletCard, uuid.UUID(u["zar"]))).balance == Decimal("1000.00")


async def test_access_rules_and_admin_overview(client: AsyncClient, admin: dict):
    owner, mid, key = await _merchant(client, admin, approve=False)
    r = await _create(client, key)
    assert r.status_code == 403 and "approval" in r.json()["error"]  # live key before approval
    read_only = (await _key(client, owner, mid, scopes=["pos:read"]))["key"]
    assert (await _create(client, read_only)).status_code == 403
    assert (await client.post(f"{API}/transactions", json=_checkout(), headers=_auth(key))).status_code in (400, 403)
    _o2, _m2, key2 = await _merchant(client, admin)
    tx = (await _create(client, key2, body=_checkout(ref="SALE-O"))).json()
    # Another merchant can't see or cancel this transaction.
    assert (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).status_code == 404
    bad = await _create(client, key2, body=_checkout(terminalId="NOPE"))
    assert bad.status_code == 422
    assert (await _create(client, key2, body=_checkout(amount=149.99))).status_code == 422  # floats refused
    overview = (await client.get("/api/admin/pos/overview", headers=admin["headers"])).json()
    assert "ZAR" in overview["byCurrency"] and overview["activeTerminals"] >= 1
    listing = (await client.get("/api/admin/pos/integrations", headers=admin["headers"])).json()
    integ = next(i for i in listing if i["merchantId"] == _m2)
    r = await client.patch(f"/api/admin/pos/integrations/{integ['id']}", json={"status": "suspended"}, headers=admin["headers"])
    assert r.status_code == 400  # a reason is required
    r = await client.patch(f"/api/admin/pos/integrations/{integ['id']}", json={"status": "suspended", "reason": "Review"},
                           headers=admin["headers"])
    assert r.status_code == 200
    assert (await _create(client, key2, body=_checkout(ref="SALE-S"))).status_code == 403


async def test_expiry_job(client: AsyncClient, admin: dict):
    _owner, _mid, key = await _merchant(client, admin)
    tx = (await _create(client, key, body=_checkout(ref="SALE-E"))).json()
    await _sql("UPDATE pos_payment_sessions SET expires_at = now() - interval '5 seconds' WHERE reference = :r",
               r=tx["transactionId"])
    from app.pos import service as pos

    async with get_session_factory()() as db:
        assert await pos.expire_due(db) >= 1
    assert (await client.get(f"{API}/transactions/{tx['transactionId']}", headers=_auth(key))).json()["status"] == "expired"
