"""Supplier invoices sent straight to a BukkaPay customer: inbox, push, only they can pay, everyone notified."""

import uuid

from httpx import AsyncClient
from sqlalchemy import select

from app.db.base import get_session_factory
from app.models.notification import Notification
from tests.conftest import TEST_PIN, fund_card
from tests.test_network import signup
from tests.test_trade import _supplier


async def _titles(user_id: str) -> list[str]:
    async with get_session_factory()() as db:
        return [n.title for n in (await db.execute(select(Notification).where(
            Notification.user_id == uuid.UUID(user_id)))).scalars()]


async def test_invoice_to_a_customer_end_to_end(client: AsyncClient):
    owner, mid = await _supplier(client)
    buyer = await signup(client, kyc_level=2)
    other = await signup(client, kyc_level=2)
    await fund_card(buyer["card_id"], "1000.00")
    await fund_card(other["card_id"], "1000.00")
    r = await client.post(f"/api/merchants/{mid}/trade-invoices", json={
        "buyerHandle": "@" + buyer["user"]["username"], "currency": "ZAR", "paymentMode": "either",
        "items": [{"description": "Cooking oil 5L", "quantity": "4", "unitPrice": "120.00", "unit": "bottle"}],
        "dueDays": 7}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["sentToApp"] is True and inv["buyerName"] == buyer["user"]["name"]
    assert "Invoice from" in " ".join(await _titles(buyer["user"]["id"]))

    inbox = (await client.get("/api/trade/invoices", headers=buyer["headers"])).json()
    assert inbox[0]["reference"] == inv["reference"] and inbox[0]["seller"]["name"]

    body = {"fromCardId": other["card_id"], "pin": TEST_PIN, "mode": "escrow"}
    r = await client.post(f"/api/trade/invoices/{inv['reference']}/pay", json=body,
                          headers={**other["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 403  # sent to someone else

    body["fromCardId"] = buyer["card_id"]
    r = await client.post(f"/api/trade/invoices/{inv['reference']}/pay", json=body,
                          headers={**buyer["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 201, r.text
    esc = r.json()["escrow"]["reference"]
    assert "Escrow funded for" in " ".join(await _titles(owner["user"]["id"]))
    r = await client.post(f"/api/trade/escrows/{esc}/confirm", json={"pin": TEST_PIN}, headers=buyer["headers"])
    assert r.status_code == 200, r.text
    assert any("released" in t for t in await _titles(owner["user"]["id"]))
    assert (await client.get("/api/trade/invoices", headers=buyer["headers"])).json()[0]["status"] == "released"


async def test_unknown_buyer_handle_is_refused(client: AsyncClient):
    owner, mid = await _supplier(client)
    r = await client.post(f"/api/merchants/{mid}/trade-invoices", json={
        "buyerHandle": "nobody-here@example.invalid", "currency": "ZAR",
        "items": [{"description": "x", "quantity": "1", "unitPrice": "10"}]}, headers=owner["headers"])
    assert r.status_code == 404
