"""Digital marketplace + subscriptions, end to end through the API, with the ledger checked at every step."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text, update

from app.db.base import get_session_factory
from app.models.commerce import (
    Subscription,
    SubscriptionInvoice,
    SubscriptionMandate,
    SubscriptionPaymentAttempt,
)
from app.models.ledger import JournalLine
from tests.conftest import TEST_PIN, fund_card

pytestmark = pytest.mark.asyncio


async def _sql(stmt: str, **params) -> None:
    async with get_session_factory()() as db:
        await db.execute(text(stmt), params)
        await db.commit()


async def _enable(*keys: str) -> None:
    for k in keys:
        await _sql("UPDATE feature_flags SET status='live' WHERE key=:k", k=k)


async def _card(client, user) -> dict:
    return (await client.get("/api/cards", headers=user["headers"])).json()[0]


async def _balance(client, user, card_id) -> Decimal:
    cards = (await client.get("/api/cards", headers=user["headers"])).json()
    return Decimal(next(c for c in cards if c["id"] == card_id)["balance"])


async def _seller(client: AsyncClient, admin: dict, owner: dict) -> str:
    r = await client.post("/api/merchants", json={"businessName": "Cloud Tools Ltd", "businessType": "online"},
                          headers=owner["headers"])
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    r = await client.post(f"/api/merchants/{mid}/marketplace/seller", json={
        "displayName": "Cloud Tools", "supportEmail": "help@cloudtools.example", "acceptTerms": True},
        headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "pending", r.text
    # Business verification must be approved before the seller can be.
    r = await client.post(f"/api/admin/marketplace/sellers/{mid}/review", json={"decision": "approve"},
                          headers=admin["headers"])
    assert r.status_code == 409
    await _sql("UPDATE merchants SET kyb_status='approved' WHERE id=:id", id=mid)
    r = await client.post(f"/api/admin/marketplace/sellers/{mid}/review", json={"decision": "approve"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "approved"
    return mid


async def _product(client, admin, owner, mid, currency, *, kind="one_time", price="20.00", trial=0,
                   delivery="access_link") -> dict:
    cats = (await client.get(f"/api/merchants/{mid}/marketplace/categories", headers=owner["headers"])).json()
    r = await client.post(f"/api/merchants/{mid}/marketplace/products", json={
        "name": "Cloud Notes Pro", "tagline": "Notes in the cloud", "categoryId": cats[0]["id"],
        "description": "A notes app for teams with sync, sharing and search.", "productType": kind,
        "currency": currency, "deliveryMethod": delivery, "deliveryDetails": "https://cloudnotes.example/activate",
        "refundDays": 14, "refundPolicy": "Full refund within 14 days, no questions asked."}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = await client.post(f"/api/merchants/{mid}/marketplace/products/{pid}/plans", json={
        "name": "Standard", "price": price, "interval": "one_time" if kind == "one_time" else "month",
        "trialDays": trial}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    plan = r.json()
    assert (await client.post(f"/api/merchants/{mid}/marketplace/products/{pid}/submit",
                              headers=owner["headers"])).status_code == 200
    r = await client.post(f"/api/admin/marketplace/products/{pid}/review", json={"decision": "approve"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "published", r.text
    return {"product_id": pid, "plan_id": plan["id"]}


async def _buy(client, user, plan_id, card_id, *, key=None, platform=None, mandate=False):
    headers = {**user["headers"], **({"X-Client-Platform": platform} if platform else {})}
    return await client.post("/api/marketplace/checkout", json={
        "planId": plan_id, "walletId": card_id, "pin": TEST_PIN, "idempotencyKey": key or uuid.uuid4().hex,
        "acceptTerms": True, "acceptMandate": mandate}, headers=headers)


async def _fee_rule(product: str, currency: str, pct: str) -> None:
    """Replace the product's fee rule (fee rules are global rows: retire earlier tests' ones)."""
    await _sql("UPDATE fee_schedules SET active = false WHERE product = :p", p=product)
    await _sql("INSERT INTO fee_schedules (id, product, currency, percentage, fixed, priority, active, created_at, "
               "updated_at) VALUES (gen_random_uuid(), :p, :c, :pct, 0, 0, true, now(), now())",
               p=product, c=currency, pct=Decimal(pct))


# ─── marketplace ────────────────────────────────────────────────────────────


async def test_marketplace_is_off_until_an_admin_turns_it_on(client: AsyncClient, user: dict, business_user: dict):
    r = await client.get("/api/marketplace/home", headers=user["headers"])
    assert r.status_code == 503  # coming soon: refused on the server, not just hidden
    r = await client.post("/api/merchants", json={"businessName": "Xeno Tools", "businessType": "online"},
                          headers=business_user["headers"])
    r = await client.post(f"/api/merchants/{r.json()['id']}/marketplace/seller", json={
        "displayName": "X", "supportEmail": "x@x.example", "acceptTerms": True}, headers=business_user["headers"])
    assert r.status_code == 503


async def test_buy_once_ledger_split_and_idempotency(client: AsyncClient, admin: dict, business_user: dict,
                                                     funded_user: dict):
    await _enable("marketplace", "marketplace.selling")
    card = await _card(client, funded_user)
    ccy = card["currency"]
    await _fee_rule("marketplace_sale", ccy, "10")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, ccy)

    listing = (await client.get("/api/marketplace/products", params={"q": "notes"}, headers=funded_user["headers"])).json()
    assert p["product_id"] in [i["id"] for i in listing["items"]]
    detail = (await client.get(f"/api/marketplace/products/{p['product_id']}", headers=funded_user["headers"])).json()
    assert detail["refundPolicy"] and detail["seller"]["supportEmail"] and detail["checkout"]["available"]
    preview = (await client.get(f"/api/marketplace/plans/{p['plan_id']}/checkout", headers=funded_user["headers"])).json()
    assert preview["totalToday"] == "20.00" and preview["fees"] == "0.00" and preview["mandate"] is None

    # Store rules: no in-app checkout on iOS until reviewed.
    r = await _buy(client, funded_user, p["plan_id"], card["id"], platform="ios")
    assert r.status_code == 403

    before = await _balance(client, funded_user, card["id"])
    key = uuid.uuid4().hex
    r = await _buy(client, funded_user, p["plan_id"], card["id"], key=key)
    assert r.status_code == 201, r.text
    order = r.json()["order"]
    assert order["status"] == "paid" and order["fulfilmentStatus"] == "delivered"
    assert order["delivery"] == "https://cloudnotes.example/activate"
    # A retried tap with the same key: same order, charged once.
    r2 = await _buy(client, funded_user, p["plan_id"], card["id"], key=key)
    assert r2.json()["order"]["id"] == order["id"] and r2.json()["replayed"] is True
    assert await _balance(client, funded_user, card["id"]) == before - Decimal("20.00")

    # Ledger: customer −20, merchant +18, BukkaPay revenue +2, balanced.
    async with get_session_factory()() as db:
        from app.models.commerce import MarketplaceOrder

        o = (await db.execute(select(MarketplaceOrder).where(MarketplaceOrder.reference == order["reference"]))).scalar_one()
        lines = (await db.execute(select(JournalLine).where(JournalLine.entry_id == o.journal_entry_id))).scalars().all()
        assert sum(line.debit for line in lines) == sum(line.credit for line in lines) == Decimal("20.00")
        assert sorted(line.credit for line in lines if line.credit) == [Decimal("2.00"), Decimal("18.00")]
        assert o.fee == Decimal("2.00")

    # The merchant sees it, with fee and net; the customer sees their order.
    mo = (await client.get(f"/api/merchants/{mid}/marketplace/orders", headers=business_user["headers"])).json()
    assert mo["items"][0]["net"] == "18.00"
    mine = (await client.get("/api/marketplace/orders", headers=funded_user["headers"])).json()
    assert mine[0]["reference"] == order["reference"]


async def test_refund_reviews_and_isolation(client: AsyncClient, admin: dict, business_user: dict,
                                            other_business_user: dict, funded_user: dict, other_user: dict):
    await _enable("marketplace", "marketplace.selling")
    card = await _card(client, funded_user)
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], delivery="manual")
    # Only buyers can review.
    assert (await client.post(f"/api/marketplace/products/{p['product_id']}/reviews", json={"rating": 5},
                              headers=other_user["headers"])).status_code == 403
    order = (await _buy(client, funded_user, p["plan_id"], card["id"])).json()["order"]
    assert order["fulfilmentStatus"] == "pending" and order["delivery"] is None  # manual: the merchant delivers
    assert (await client.post(f"/api/marketplace/products/{p['product_id']}/reviews", json={"rating": 4, "comment": "Good"},
                              headers=funded_user["headers"])).status_code == 201

    # Another customer / merchant can't see or touch it.
    assert (await client.get(f"/api/marketplace/orders/{order['id']}", headers=other_user["headers"])).status_code == 404
    other = (await client.post("/api/merchants", json={"businessName": "Other", "businessType": "online"},
                               headers=other_business_user["headers"])).json()
    assert (await client.get(f"/api/merchants/{mid}/marketplace/orders",
                             headers=other_business_user["headers"])).status_code == 403
    assert (await client.post(f"/api/merchants/{other['id']}/marketplace/orders/{order['id']}/fulfil",
                              json={"delivery": "key-123"}, headers=other_business_user["headers"])).status_code == 404

    r = await client.post(f"/api/merchants/{mid}/marketplace/orders/{order['id']}/fulfil",
                          json={"delivery": "Licence key: ABCD-1234"}, headers=business_user["headers"])
    assert r.status_code == 200
    got = (await client.get(f"/api/marketplace/orders/{order['id']}", headers=funded_user["headers"])).json()
    assert got["delivery"] == "Licence key: ABCD-1234"

    before = await _balance(client, funded_user, card["id"])
    r = await client.post(f"/api/merchants/{mid}/marketplace/orders/{order['id']}/refund",
                          json={"reason": "Customer asked", "pin": TEST_PIN}, headers=business_user["headers"])
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert await _balance(client, funded_user, card["id"]) == before + Decimal("20.00")
    r = await client.post(f"/api/merchants/{mid}/marketplace/orders/{order['id']}/refund",
                          json={"reason": "Again", "pin": TEST_PIN}, headers=business_user["headers"])
    assert r.status_code == 400
    # A refunded order no longer shows what was delivered.
    assert (await client.get(f"/api/marketplace/orders/{order['id']}", headers=funded_user["headers"])).json()["delivery"] is None


async def test_editing_a_published_product_sends_it_back_to_review(client: AsyncClient, admin: dict,
                                                                   business_user: dict, user: dict):
    await _enable("marketplace", "marketplace.selling")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, "USD")
    r = await client.patch(f"/api/merchants/{mid}/marketplace/products/{p['product_id']}",
                           json={"name": "Cloud Notes Ultra"}, headers=business_user["headers"])
    assert r.json()["status"] == "pending_review"
    assert (await client.get(f"/api/marketplace/products/{p['product_id']}", headers=user["headers"])).status_code == 404
    # Suspending the seller takes all their products down.
    await client.post(f"/api/admin/marketplace/products/{p['product_id']}/review", json={"decision": "approve"},
                      headers=admin["headers"])
    r = await client.post(f"/api/admin/marketplace/sellers/{mid}/review", json={"decision": "suspend"},
                          headers=admin["headers"])
    assert r.status_code == 400  # needs a reason
    await client.post(f"/api/admin/marketplace/sellers/{mid}/review", json={"decision": "suspend", "note": "Complaints"},
                      headers=admin["headers"])
    assert (await client.get(f"/api/marketplace/products/{p['product_id']}", headers=user["headers"])).status_code == 404


# ─── subscriptions ──────────────────────────────────────────────────────────


async def _due(sub_id: str) -> None:
    async with get_session_factory()() as db:
        await db.execute(update(Subscription).where(Subscription.id == uuid.UUID(sub_id))
                         .values(next_billing_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()


async def _bill() -> dict:
    from app.commerce import subscriptions

    return await subscriptions.run_due(get_session_factory())


async def test_subscription_lifecycle(client: AsyncClient, admin: dict, business_user: dict, user: dict):
    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    ccy = card["currency"]
    await fund_card(card["id"], "25.00")
    await _fee_rule("subscription_charge", ccy, "5")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, ccy, kind="subscription", price="20.00")

    preview = (await client.get(f"/api/marketplace/plans/{p['plan_id']}/checkout", headers=user["headers"])).json()
    assert preview["recurring"] and "every month" in preview["mandate"] and "until I cancel" in preview["mandate"]
    r = await _buy(client, user, p["plan_id"], card["id"])  # no mandate accepted
    assert r.status_code == 400 and "Authorise" in r.json()["error"]
    r = await _buy(client, user, p["plan_id"], card["id"], mandate=True)
    assert r.status_code == 201, r.text
    sub = r.json()["subscription"]
    assert sub["status"] == "active" and r.json()["order"]["kind"] == "subscription_start"
    assert await _balance(client, user, card["id"]) == Decimal("5.00")
    assert (await _buy(client, user, p["plan_id"], card["id"], mandate=True)).status_code == 409  # already subscribed

    async with get_session_factory()() as db:
        m = (await db.execute(select(SubscriptionMandate).where(SubscriptionMandate.customer_id == uuid.UUID(user["user"]["id"])))).scalar_one()
        assert m.max_amount == Decimal("20.00") and m.ip and "20.00" in m.wording

    # Renewal fails (5.00 left): past due, attempt recorded, retried later; nothing taken.
    await _due(sub["id"])
    assert (await _bill()).get("failed") == 1
    detail = (await client.get(f"/api/subscriptions/{sub['id']}", headers=user["headers"])).json()
    assert detail["status"] == "past_due" and detail["graceUntil"]
    assert await _balance(client, user, card["id"]) == Decimal("5.00")
    # The customer tops up and retries: renewed, same invoice.
    await fund_card(card["id"], "15.00")
    r = await client.post(f"/api/subscriptions/{sub['id']}/retry", headers=user["headers"])
    assert r.json()["outcome"] == "renewed", r.text
    assert await _balance(client, user, card["id"]) == Decimal("0.00")
    async with get_session_factory()() as db:
        invoices = (await db.execute(select(SubscriptionInvoice).where(
            SubscriptionInvoice.subscription_id == uuid.UUID(sub["id"])))).scalars().all()
        assert sorted(i.status for i in invoices) == ["paid", "paid"]
        attempts = (await db.execute(select(func.count(SubscriptionPaymentAttempt.id)))).scalar_one()
        assert attempts >= 3

    # Cancel: no more charges; ends at period end without charging.
    r = await client.post(f"/api/subscriptions/{sub['id']}/cancel", headers=user["headers"])
    assert r.json()["cancelAtPeriodEnd"] is True
    await fund_card(card["id"], "100.00")
    async with get_session_factory()() as db:
        await db.execute(update(Subscription).where(Subscription.id == uuid.UUID(sub["id"])).values(
            current_period_end=datetime.now(UTC) - timedelta(minutes=2),
            next_billing_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()
    assert (await _bill()).get("ended") == 1
    assert (await client.get(f"/api/subscriptions/{sub['id']}", headers=user["headers"])).json()["status"] == "cancelled"
    assert await _balance(client, user, card["id"]) == Decimal("100.00")


async def test_grace_period_ends_in_expiry(client: AsyncClient, admin: dict, business_user: dict, user: dict):
    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    await fund_card(card["id"], "20.00")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], kind="subscription")
    sub = (await _buy(client, user, p["plan_id"], card["id"], mandate=True)).json()["subscription"]
    await _due(sub["id"])
    await _bill()
    await _sql("UPDATE subscriptions SET grace_until = now() - interval '1 minute', "
               "next_billing_at = now() - interval '1 minute' WHERE id = :id", id=sub["id"])
    assert (await _bill()).get("expired") == 1
    assert (await client.get(f"/api/subscriptions/{sub['id']}", headers=user["headers"])).json()["status"] == "expired"


async def test_trial_once_and_plan_change_at_renewal(client: AsyncClient, admin: dict, business_user: dict, user: dict):
    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    await fund_card(card["id"], "100.00")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], kind="subscription", trial=7)
    r = await _buy(client, user, p["plan_id"], card["id"], mandate=True)
    sub = r.json()["subscription"]
    assert sub["status"] == "trialing" and r.json()["order"] is None  # nothing charged during the trial
    assert await _balance(client, user, card["id"]) == Decimal("100.00")

    # A second plan; switching is scheduled for the next renewal with a new authorisation.
    r = await client.post(f"/api/merchants/{mid}/marketplace/products/{p['product_id']}/plans",
                          json={"name": "Team", "price": "35.00", "interval": "month"}, headers=business_user["headers"])
    team = r.json()
    r = await client.post(f"/api/subscriptions/{sub['id']}/change-plan", json={"planId": team["id"]},
                          headers=user["headers"])
    assert r.status_code == 400  # no authorisation for the new amount
    r = await client.post(f"/api/subscriptions/{sub['id']}/change-plan", json={"planId": team["id"], "acceptMandate": True},
                          headers=user["headers"])
    assert r.json()["pendingPlanId"] == team["id"]
    await _due(sub["id"])
    assert (await _bill()).get("renewed") == 1
    assert await _balance(client, user, card["id"]) == Decimal("65.00")  # the trial ended; Team price charged

    # Cancel and come back: no second trial.
    await client.post(f"/api/subscriptions/{sub['id']}/cancel", headers=user["headers"])
    await _sql("UPDATE subscriptions SET status='cancelled' WHERE id=:id", id=sub["id"])
    r = await _buy(client, user, p["plan_id"], card["id"], mandate=True)
    assert r.json()["subscription"]["status"] == "active" and r.json()["order"]["amount"] == "20.00"


async def test_merchant_and_admin_views(client: AsyncClient, admin: dict, business_user: dict,
                                        other_business_user: dict, user: dict):
    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    await fund_card(card["id"], "50.00")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], kind="subscription")
    sub = (await _buy(client, user, p["plan_id"], card["id"], mandate=True)).json()["subscription"]

    subs = (await client.get(f"/api/merchants/{mid}/marketplace/subscribers", headers=business_user["headers"])).json()
    assert subs[0]["id"] == sub["id"] and subs[0]["customer"]["name"]
    assert (await client.get(f"/api/merchants/{mid}/marketplace/subscribers",
                             headers=other_business_user["headers"])).status_code == 403
    ov = (await client.get("/api/admin/ecosystem/overview", headers=admin["headers"])).json()
    assert ov["subscriptions"]["active"] >= 1 and ov["byCurrency"] and "not profit" in ov["notes"]
    d = (await client.get(f"/api/admin/subscriptions/{sub['id']}", headers=admin["headers"])).json()
    assert d["mandates"][0]["wording"] and d["mandates"][0]["current"] is True
    # Admin cancel needs a reason; then nothing more is charged.
    assert (await client.post(f"/api/admin/subscriptions/{sub['id']}/cancel", json={"reason": "short"},
                              headers=admin["headers"])).status_code == 400
    r = await client.post(f"/api/admin/subscriptions/{sub['id']}/cancel",
                          json={"reason": "Billing complaint upheld (ticket 42)"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


async def test_commerce_admin_routes_are_dangerous():
    from app.governance.danger import DANGEROUS

    for route in ("/marketplace/sellers/{merchant_id}/review", "/marketplace/products/{product_id}/review",
                  "/subscriptions/{sub_id}/cancel"):
        assert ("POST", route) in DANGEROUS


def test_month_arithmetic_clamps_to_month_end():
    from app.commerce.subscriptions import add_interval

    jan31 = datetime(2027, 1, 31, 10, tzinfo=UTC)
    assert add_interval(jan31, "month") == datetime(2027, 2, 28, 10, tzinfo=UTC)
    assert add_interval(jan31, "year") == datetime(2028, 1, 31, 10, tzinfo=UTC)
    assert add_interval(jan31, "month", 13 // 13 * 2) == datetime(2027, 3, 31, 10, tzinfo=UTC)
    assert add_interval(jan31, "week") == datetime(2027, 2, 7, 10, tzinfo=UTC)
