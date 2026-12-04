"""Partial refunds (fee returned in proportion, adding up exactly), customer refund requests with merchant
decision and escalation to BukkaPay, and review moderation."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.db.base import get_session_factory
from app.models.commerce import MarketplaceOrder, MarketplaceRefundRequest
from tests.conftest import TEST_PIN
from tests.test_commerce import _balance, _buy, _card, _enable, _fee_rule, _product, _seller

pytestmark = pytest.mark.asyncio


async def _bought(client, admin, owner, buyer, *, price="20.00", fee_pct=None):
    await _enable("marketplace", "marketplace.selling")
    card = await _card(client, buyer)
    if fee_pct:
        await _fee_rule("marketplace_sale", card["currency"], fee_pct)
    mid = await _seller(client, admin, owner)
    p = await _product(client, admin, owner, mid, card["currency"], price=price)
    order = (await _buy(client, buyer, p["plan_id"], card["id"])).json()["order"]
    return mid, card, p, order


async def _order(ref: str) -> MarketplaceOrder:
    async with get_session_factory()() as db:
        return (await db.execute(select(MarketplaceOrder).where(MarketplaceOrder.reference == ref))).scalar_one()


async def test_partial_refunds_return_the_fee_in_proportion(client: AsyncClient, admin: dict, business_user: dict,
                                                            funded_user: dict):
    mid, card, _, order = await _bought(client, admin, business_user, funded_user, price="10.00", fee_pct="7")
    before = await _balance(client, funded_user, card["id"])
    h = business_user["headers"]
    url = f"/api/merchants/{mid}/marketplace/orders/{order['id']}/refund"
    for part in ("3.33", "3.33"):
        r = await client.post(url, json={"reason": "Partial", "pin": TEST_PIN, "amount": part}, headers=h)
        assert r.status_code == 200 and r.json()["status"] == "paid", r.text
    assert (await client.post(url, json={"reason": "Too much", "pin": TEST_PIN, "amount": "5.00"}, headers=h)).status_code == 400
    r = await client.post(url, json={"reason": "The rest", "pin": TEST_PIN}, headers=h)  # remaining 3.34
    assert r.json()["status"] == "refunded" and r.json()["refundedAmount"] == "10.00"
    assert await _balance(client, funded_user, card["id"]) == before + Decimal("10.00")
    # The fee (0.70) came back exactly across the three partial refunds.
    from app.models.ledger import JournalEntry

    async with get_session_factory()() as db:
        o = (await db.execute(select(MarketplaceOrder).where(MarketplaceOrder.id == uuid.UUID(order["id"])))).scalar_one()
        assert o.fee == Decimal("0.70")
        refunds = (await db.execute(select(JournalEntry).where(JournalEntry.kind == "marketplace_refund"))).scalars().all()
        mine = [e for e in refunds if (e.details or {}).get("order_id") == order["id"]]
        assert len(mine) == 3
        assert sum(Decimal(e.details["fee_returned"]) for e in mine) == Decimal("0.70")


async def test_refund_request_flow_and_escalation(client: AsyncClient, admin: dict, business_user: dict,
                                                  funded_user: dict, other_user: dict):
    mid, card, _, order = await _bought(client, admin, business_user, funded_user)
    base = f"/api/marketplace/orders/{order['id']}/refund-request"
    assert (await client.post(base, json={"reason": "short"}, headers=funded_user["headers"])).status_code == 400
    assert (await client.post(base, json={"reason": "It doesn't work on my device"},
                              headers=other_user["headers"])).status_code == 404
    r = await client.post(base, json={"reason": "It doesn't work on my device", "amount": "8.00"},
                          headers=funded_user["headers"])
    assert r.status_code == 201 and r.json()["withinPolicy"] is True, r.text
    rid = r.json()["id"]
    assert (await client.post(base, json={"reason": "Asking again for the refund"},
                              headers=funded_user["headers"])).status_code == 409

    h = business_user["headers"]
    reqs = (await client.get(f"/api/merchants/{mid}/marketplace/refund-requests", headers=h)).json()
    assert reqs[0]["id"] == rid and reqs[0]["amount"] == "8.00"
    assert (await client.post(f"/api/merchants/{mid}/marketplace/refund-requests/{rid}/decline", json={"response": "no"},
                              headers=h)).status_code == 400  # needs an explanation
    before = await _balance(client, funded_user, card["id"])
    r = await client.post(f"/api/merchants/{mid}/marketplace/refund-requests/{rid}/approve",
                          json={"pin": TEST_PIN, "amount": "5.00"}, headers=h)
    assert r.json()["status"] == "approved", r.text
    assert await _balance(client, funded_user, card["id"]) == before + Decimal("5.00")

    # One request per order, ever.
    assert (await client.post(base, json={"reason": "Asking again for the rest please"},
                              headers=funded_user["headers"])).status_code == 409

    # Another order's request goes unanswered → escalated → BukkaPay decides.
    p2 = (await client.get("/api/marketplace/orders", headers=funded_user["headers"])).json()
    plan_id = p2[0]["plan"]["id"]
    order2 = (await _buy(client, funded_user, plan_id, card["id"])).json()["order"]
    r = await client.post(f"/api/marketplace/orders/{order2['id']}/refund-request",
                          json={"reason": "Not what was described at all"}, headers=funded_user["headers"])
    rid2 = r.json()["id"]
    assert (await client.post(f"/api/admin/marketplace/refund-requests/{rid2}/decide",
                              json={"approve": True, "response": "Merchant did not answer in time"},
                              headers=admin["headers"])).status_code == 400  # not escalated yet
    async with get_session_factory()() as db:
        await db.execute(update(MarketplaceRefundRequest).where(MarketplaceRefundRequest.id == uuid.UUID(rid2))
                         .values(created_at=MarketplaceRefundRequest.created_at - timedelta(days=6)))
        await db.commit()
    from app.commerce import marketplace

    async with get_session_factory()() as db:
        assert await marketplace.escalate_stale_refund_requests(db) == 1
        await db.commit()
    listed = (await client.get("/api/admin/marketplace/refund-requests", headers=admin["headers"])).json()
    assert [x["id"] for x in listed] == [rid2]
    r = await client.post(f"/api/admin/marketplace/refund-requests/{rid2}/decide",
                          json={"approve": True, "response": "Merchant did not answer in time"}, headers=admin["headers"])
    assert r.json()["status"] == "approved", r.text
    assert (await _order(order2["reference"])).status == "refunded"


async def test_refund_abuse_controls(client: AsyncClient, admin: dict, business_user: dict, funded_user: dict):
    mid, card, p, order = await _bought(client, admin, business_user, funded_user)
    # Outside the refund window: refused.
    async with get_session_factory()() as db:
        await db.execute(update(MarketplaceOrder).where(MarketplaceOrder.id == uuid.UUID(order["id"]))
                         .values(created_at=datetime.now(UTC) - timedelta(days=15)))
        await db.commit()
    r = await client.post(f"/api/marketplace/orders/{order['id']}/refund-request",
                          json={"reason": "Changed my mind about it"}, headers=funded_user["headers"])
    assert r.status_code == 403 and "window" in r.json()["error"]
    # Three requests in 30 days, then the limit.
    for i in range(3):
        o = (await _buy(client, funded_user, p["plan_id"], card["id"])).json()["order"]
        r = await client.post(f"/api/marketplace/orders/{o['id']}/refund-request",
                              json={"reason": f"Request number {i} for testing"}, headers=funded_user["headers"])
        assert r.status_code == 201, r.text
        await client.post(f"/api/marketplace/refund-requests/{r.json()['id']}/cancel", headers=funded_user["headers"])
    o = (await _buy(client, funded_user, p["plan_id"], card["id"])).json()["order"]
    r = await client.post(f"/api/marketplace/orders/{o['id']}/refund-request",
                          json={"reason": "One more request for testing"}, headers=funded_user["headers"])
    assert r.status_code == 429  # cancelled requests still count


async def test_repeat_refunds_go_to_support(client: AsyncClient, admin: dict, business_user: dict, funded_user: dict):
    from app.models.platform import RiskEvent

    mid, card, p, order = await _bought(client, admin, business_user, funded_user)
    h = business_user["headers"]
    orders = [order] + [(await _buy(client, funded_user, p["plan_id"], card["id"])).json()["order"] for _ in range(3)]
    for o in orders[:3]:  # the merchant refunds three of them voluntarily
        r = await client.post(f"/api/merchants/{mid}/marketplace/orders/{o['id']}/refund",
                              json={"reason": "Goodwill", "pin": TEST_PIN}, headers=h)
        assert r.status_code == 200, r.text
    r = await client.post(f"/api/marketplace/orders/{orders[3]['id']}/refund-request",
                          json={"reason": "I want this one refunded too"}, headers=funded_user["headers"])
    assert r.status_code == 403 and "support" in r.json()["error"]
    async with get_session_factory()() as db:
        assert (await db.execute(select(RiskEvent).where(RiskEvent.rule == "marketplace_refund_frequency"))).scalars().first()


async def test_admin_hides_a_review(client: AsyncClient, admin: dict, business_user: dict, funded_user: dict):
    mid, card, p, order = await _bought(client, admin, business_user, funded_user)
    await client.post(f"/api/marketplace/products/{p['product_id']}/reviews", json={"rating": 1, "comment": "Abusive text"},
                      headers=funded_user["headers"])
    rv = (await client.get("/api/admin/marketplace/reviews", headers=admin["headers"])).json()[0]
    r = await client.post(f"/api/admin/marketplace/reviews/{rv['id']}/status", json={"status": "hidden"},
                          headers=admin["headers"])
    assert r.json()["status"] == "hidden"
    detail = (await client.get(f"/api/marketplace/products/{p['product_id']}", headers=funded_user["headers"])).json()
    assert detail["reviewList"] == [] and detail["reviews"] == 0


async def test_admin_refund_decision_is_dangerous():
    from app.governance.danger import DANGEROUS

    assert ("POST", "/marketplace/refund-requests/{request_id}/decide") in DANGEROUS
