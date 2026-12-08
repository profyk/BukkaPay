"""Merchant money actions over HTTP: POS refunds from the dashboard (refund role + PIN, idempotent, money back to the
customer), opening an escrow dispute as the seller (own escrows only; a disputed escrow can't be released by the
buyer), and cancelling trade invoices (unpaid only, own invoices only, a cancelled invoice takes no money)."""
import uuid
from decimal import Decimal

from httpx import AsyncClient

from app.db.base import get_session_factory
from app.models.wallet import WalletCard
from tests.conftest import TEST_PIN, signup_business
from tests.test_ledger import assert_ledger_consistent
from tests.test_pos_connect import _checkout, _create, _customer, _merchant, _pay
from tests.test_trade import _invoice, _key, _supplier


async def _staff(client: AsyncClient, owner: dict, mid: str, role: str) -> dict:
    r = await client.post(f"/api/merchants/{mid}/staff", json={"name": f"{role} staff", "role": role}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    code = r.json()["staff"]["inviteCode"]
    member = await signup_business(client, f"{role} member")
    r = await client.post("/api/merchants/staff/link", json={"inviteCode": code}, headers=member["headers"])
    assert r.status_code in (200, 201), r.text
    return member


async def _zar(u: dict) -> Decimal:
    async with get_session_factory()() as db:
        return (await db.get(WalletCard, uuid.UUID(u["zar"]))).balance


async def test_dashboard_pos_refund_needs_the_role_and_pin_and_pays_back_once(client: AsyncClient, admin: dict):
    owner, mid, key = await _merchant(client, admin)
    u = await _customer(client)
    tx = (await _create(client, key, body=_checkout(amount="120.00", ref="SALE-DASH"))).json()
    assert (await _pay(client, u, tx["transactionId"], u["zar"])).status_code == 200
    assert await _zar(u) == Decimal("880.00")
    url = f"/api/merchants/{mid}/pos/refunds"
    body = {"transactionId": tx["transactionId"], "amount": "20.00", "reason": "Wrong size", "pin": TEST_PIN}

    cashier = await _staff(client, owner, mid, "cashier")
    r = await client.post(url, json=body, headers={**cashier["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 403, r.text  # cashiers take payments, they don't refund them
    r = await client.post(url, json={**body, "pin": "0000"}, headers={**owner["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code in (400, 401, 403), r.text
    assert await _zar(u) == Decimal("880.00")

    idem = uuid.uuid4().hex
    r = await client.post(url, json=body, headers={**owner["headers"], "Idempotency-Key": idem})
    assert r.status_code == 201 and r.json()["status"] == "successful", r.text
    again = await client.post(url, json=body, headers={**owner["headers"], "Idempotency-Key": idem})
    assert again.json()["refundId"] == r.json()["refundId"]  # a double click refunds once
    assert await _zar(u) == Decimal("900.00")
    other_owner, other_mid, _ = await _merchant(client, admin)
    r = await client.post(f"/api/merchants/{other_mid}/pos/refunds", json=body,
                          headers={**other_owner["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 404, r.text  # another business can't refund this sale
    assert await _zar(u) == Decimal("900.00")
    await assert_ledger_consistent()


async def test_seller_dispute_is_own_escrows_only_and_blocks_release(client: AsyncClient, funded_user: dict):
    owner, mid = await _supplier(client)
    inv = await _invoice(client, owner, mid, mode="escrow", qty="1", price="80")
    r = await client.post(f"/api/trade/invoices/{inv['reference']}/pay", headers={**funded_user["headers"], **_key()},
                          json={"fromCardId": funded_user["card_id"], "pin": TEST_PIN, "mode": "escrow"})
    assert r.status_code == 201, r.text
    ref = r.json()["escrow"]["reference"]
    rival, rival_mid = await _supplier(client)
    r = await client.post(f"/api/merchants/{rival_mid}/escrows/{ref}/dispute", json={"reason": "Not ours at all"},
                          headers=rival["headers"])
    assert r.status_code == 404, r.text
    r = await client.post(f"/api/merchants/{mid}/escrows/{ref}/dispute", json={"reason": "Buyer refused delivery"},
                          headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "disputed", r.text
    r = await client.post(f"/api/trade/escrows/{ref}/confirm", headers=funded_user["headers"], json={"pin": TEST_PIN})
    assert r.status_code == 409  # the money waits for BukkaPay's decision
    await assert_ledger_consistent()


async def test_only_unpaid_own_invoices_can_be_cancelled(client: AsyncClient, funded_user: dict):
    owner, mid = await _supplier(client)
    rival, rival_mid = await _supplier(client)
    open_inv = await _invoice(client, owner, mid, qty="1", price="30")
    url = f"/api/merchants/{mid}/trade-invoices/{open_inv['reference']}/cancel"
    assert (await client.post(f"/api/merchants/{rival_mid}/trade-invoices/{open_inv['reference']}/cancel",
                              headers=rival["headers"])).status_code == 404
    r = await client.post(url, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
    r = await client.post(f"/api/trade/invoices/{open_inv['reference']}/pay", headers={**funded_user["headers"], **_key()},
                          json={"fromCardId": funded_user["card_id"], "pin": TEST_PIN, "mode": "instant"})
    assert r.status_code == 409, r.text  # cancelled: takes no money

    paid = await _invoice(client, owner, mid, qty="1", price="25")
    r = await client.post(f"/api/trade/invoices/{paid['reference']}/pay", headers={**funded_user["headers"], **_key()},
                          json={"fromCardId": funded_user["card_id"], "pin": TEST_PIN, "mode": "instant"})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/merchants/{mid}/trade-invoices/{paid['reference']}/cancel", headers=owner["headers"])
    assert r.status_code == 409  # paid: refund it instead
    await assert_ledger_consistent()
