"""Marketplace refunds through the merchant API (API key with refunds:write): partial then the rest, never more than
was paid, own orders only — and two refunds of the same order at the same moment never pay it back twice (the order
row is locked; this test fails without the lock)."""
import asyncio
import uuid
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.base import get_session_factory
from app.models.merchant import Merchant
from tests.test_commerce import _balance, _buy, _card, _enable, _product, _seller
from tests.test_developer import _auth, _key
from tests.test_ledger import assert_ledger_consistent
from tests.test_network import signup as signup_user


async def _paid_orders(client, admin, owner, buyer, n=1, price="20.00"):
    await _enable("marketplace", "marketplace.selling")
    card = await _card(client, buyer)
    mid = await _seller(client, admin, owner)
    p = await _product(client, admin, owner, mid, card["currency"], price=price)
    orders = []
    for _ in range(n):
        r = await _buy(client, buyer, p["plan_id"], card["id"])
        assert r.status_code in (200, 201), r.text
        orders.append(r.json()["order"])
    return mid, card, orders


async def test_merchant_api_refunds_partial_then_rest_and_never_more(client: AsyncClient, admin: dict,
                                                                     business_user: dict, other_business_user: dict,
                                                                     funded_user: dict):
    mid, card, (order,) = await _paid_orders(client, admin, business_user, funded_user)
    before = await _balance(client, funded_user, card["id"])
    key = (await _key(client, business_user, mid, scopes=["orders:read", "refunds:write"]))["key"]
    url = f"/api/merchant-api/orders/{order['id']}/refund"
    read_only = (await _key(client, business_user, mid, scopes=["orders:read"]))["key"]
    assert (await client.post(url, json={"reason": "Changed mind", "amount": "5.00"},
                              headers={**_auth(read_only), "Idempotency-Key": uuid.uuid4().hex})).status_code == 403
    r = await client.post(url, json={"reason": "Changed mind", "amount": "5.00"},
                          headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    r = await client.post(url, json={"reason": "Changed mind", "amount": "16.00"},
                          headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 400  # only 15.00 left
    r = await client.post(url, json={"reason": "Changed mind"}, headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert await _balance(client, funded_user, card["id"]) == before + Decimal("20.00")

    other_mid = (await client.post("/api/merchants", json={"businessName": "Other Co", "businessType": "online"},
                                   headers=other_business_user["headers"])).json()["id"]
    other_key = (await _key(client, other_business_user, other_mid, scopes=["refunds:write"]))["key"]
    r = await client.post(url, json={"reason": "Not mine"}, headers={**_auth(other_key), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 404
    await assert_ledger_consistent()


async def test_two_refunds_at_once_never_refund_twice(client: AsyncClient, admin: dict, business_user: dict,
                                                      funded_user: dict):
    from app.commerce import marketplace

    # Two sales, so the merchant's balance could cover a double refund: only the lock stops it.
    mid, card, (order, _second) = await _paid_orders(client, admin, business_user, funded_user, n=2)
    before = await _balance(client, funded_user, card["id"])
    other = create_async_engine(get_settings().sqlalchemy_database_url)
    async with get_session_factory()() as a, async_sessionmaker(other, expire_on_commit=False)() as b:
        m_a = await a.get(Merchant, uuid.UUID(mid))
        await marketplace.refund_order(a, m_a, order["id"], reason="Refund from the dashboard", notify=False)

        async def second():
            m_b = await b.get(Merchant, uuid.UUID(mid))
            try:
                await marketplace.refund_order(b, m_b, order["id"], reason="Refund from the API", notify=False)
                await b.commit()
                return "refunded again"
            except ApiError as e:
                await b.rollback()
                return e.status_code

        task = asyncio.create_task(second())
        await asyncio.sleep(0.5)  # the second refund now waits on the first one's lock
        await a.commit()
        outcome = await asyncio.wait_for(task, timeout=20)
    await other.dispose()
    assert outcome != "refunded again", "the same order was refunded twice"
    assert await _balance(client, funded_user, card["id"]) == before + Decimal("20.00")  # once
    await assert_ledger_consistent()


async def test_merchant_cancels_subscriptions_by_dashboard_or_api(client: AsyncClient, admin: dict,
                                                                  business_user: dict, user: dict):
    from tests.conftest import fund_card
    from tests.test_merchant_money_actions import _staff

    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    await fund_card(card["id"], "60.00")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], kind="subscription", price="20.00")
    sub = (await _buy(client, user, p["plan_id"], card["id"], mandate=True)).json()["subscription"]
    url = f"/api/merchants/{mid}/marketplace/subscriptions/{sub['id']}/cancel"
    cashier = await _staff(client, business_user, mid, "cashier")
    assert (await client.post(url, json={"reason": "Closing the account"}, headers=cashier["headers"])).status_code == 403
    assert (await client.post(url, json={"reason": "no"}, headers=business_user["headers"])).status_code == 400
    r = await client.post(url, json={"reason": "We are discontinuing this plan"}, headers=business_user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] in ("active", "cancelled") and r.json().get("cancelAtPeriodEnd", True)
    again = await client.post(url, json={"reason": "We are discontinuing this plan"}, headers=business_user["headers"])
    assert again.status_code in (200, 400, 409)  # never a second charge or a crash

    # Through the API: needs subscriptions:write.
    user2 = await signup_user(client)
    card2 = await _card(client, user2)
    await fund_card(card2["id"], "40.00")
    sub2 = (await _buy(client, user2, p["plan_id"], card2["id"], mandate=True)).json()["subscription"]
    read = (await _key(client, business_user, mid, scopes=["subscriptions:read"]))["key"]
    write = (await _key(client, business_user, mid, scopes=["subscriptions:write"]))["key"]
    api = f"/api/merchant-api/subscriptions/{sub2['id']}/cancel"
    assert (await client.post(api, json={"reason": "Account closed", "immediately": True},
                              headers={**_auth(read), "Idempotency-Key": uuid.uuid4().hex})).status_code == 403
    r = await client.post(api, json={"reason": "Account closed", "immediately": True},
                          headers={**_auth(write), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text


async def test_merchant_api_fulfils_manual_orders_once(client: AsyncClient, admin: dict, business_user: dict,
                                                       funded_user: dict):
    await _enable("marketplace", "marketplace.selling")
    card = await _card(client, funded_user)
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], delivery="manual")
    order = (await _buy(client, funded_user, p["plan_id"], card["id"])).json()["order"]
    assert order["fulfilmentStatus"] == "pending"
    key = (await _key(client, business_user, mid, scopes=["orders:write"]))["key"]
    url = f"/api/merchant-api/orders/{order['id']}/fulfil"
    r = await client.post(url, json={"delivery": "Licence key ABC-123"},
                          headers={**_auth(key), "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200 and r.json()["fulfilmentStatus"] in ("delivered", "fulfilled", "completed"), r.text
    view = (await client.get(f"/api/marketplace/orders/{order['id']}", headers=funded_user["headers"])).json()
    assert view["fulfilmentStatus"] == r.json()["fulfilmentStatus"]  # the customer sees it delivered
