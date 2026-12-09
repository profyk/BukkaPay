"""Customer money actions over HTTP that had no test: default wallet, deleting a payout recipient (own only; a
deleted recipient can't be paid), saving links, autopay records (stored only — no execution engine exists), the
wallet a subscription is paid from (own wallet in the right currency), cancelling a trade payment (own and still open;
no money has moved before approval), and withdrawing a card dispute (own and open)."""
import uuid
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.db.base import get_session_factory
from tests.conftest import fund_card
from tests.test_cards import authorize, card_holder, clear
from tests.test_commerce import _buy, _card, _enable, _product, _seller
from tests.test_ledger import assert_ledger_consistent, card_balance, stitch_sandbox  # noqa: F401
from tests.test_network import signup
from tests.test_payouts import _recipient, _sender
from tests.test_trade import _invoice, _supplier
from tests.test_trade_compliance import _pay_invoice, _verified


async def test_default_wallet_is_own_wallets_only(client: AsyncClient):
    u, other = await signup(client), await signup(client)
    cards = (await client.get("/api/cards", headers=u["headers"])).json()
    target = cards[-1]["id"]
    r = await client.patch(f"/api/cards/{target}/set-default", headers=u["headers"])
    assert r.status_code == 200 and r.json()["isDefault"] is True, r.text
    after = (await client.get("/api/cards", headers=u["headers"])).json()
    assert [c["id"] for c in after if c["isDefault"]] == [target]  # exactly one default
    assert (await client.patch(f"/api/cards/{target}/set-default", headers=other["headers"])).status_code == 404


async def test_deleted_recipient_is_gone_for_new_payouts_only(client: AsyncClient):
    u = await _sender(client)
    other = await _sender(client)
    rcp = await _recipient(client, u)
    assert (await client.delete(f"/api/payouts/recipients/{rcp['id']}", headers=other["headers"])).status_code == 404
    assert (await client.delete(f"/api/payouts/recipients/{rcp['id']}", headers=u["headers"])).status_code == 204
    listed = (await client.get("/api/payouts/recipients", headers=u["headers"])).json()
    assert rcp["id"] not in [x["id"] for x in listed]
    r = await client.post("/api/payouts/quote", json={"sourceWalletId": u["card_id"], "recipientId": rcp["id"],
                                                      "amount": 1000}, headers=u["headers"])
    assert r.status_code == 404  # can't pay a deleted recipient


async def test_save_and_unsave_a_link(client: AsyncClient):
    owner, u = await signup(client), await signup(client)
    link = (await client.post("/api/payment-links", json={"amount": "15.00"}, headers=owner["headers"])).json()
    assert (await client.post(f"/api/payment-links/{link['id']}/save", headers=u["headers"])).status_code == 200
    assert (await client.post(f"/api/payment-links/{link['id']}/save", headers=u["headers"])).status_code == 200  # idempotent
    assert (await client.post(f"/api/payment-links/{uuid.uuid4()}/save", headers=u["headers"])).status_code == 404
    assert (await client.delete(f"/api/payment-links/{link['id']}/save", headers=u["headers"])).status_code == 200


async def test_autopay_reminders_are_validated_and_move_no_money(client: AsyncClient):
    u = await signup(client)
    await fund_card(u["card_id"], "100.00")
    r = await client.post("/api/autopays", json={"billName": "Electricity", "amount": "not-a-number", "frequency": "monthly",
                                                 "nextPaymentDate": "2027-01-01T00:00:00Z"}, headers=u["headers"])
    assert r.status_code == 400
    r = await client.post("/api/autopays", json={"billName": "Electricity", "amount": "50.00", "frequency": "monthly",
                                                 "nextPaymentDate": "2027-01-01T00:00:00Z"}, headers=u["headers"])
    assert r.status_code == 201, r.text
    for bad in ({"frequency": "hourly"}, {"amount": "-5"}, {"billName": ""}):
        body = {"billName": "Water", "amount": "10.00", "frequency": "monthly", **bad}
        assert (await client.post("/api/autopays", json=body, headers=u["headers"])).status_code == 400, bad
    assert await card_balance(u["card_id"]) == Decimal("100.00")  # no payee = reminder only (tests/test_autopays.py pays)


async def test_subscription_wallet_must_be_own_and_same_currency(client: AsyncClient, admin: dict, business_user: dict,
                                                                 user: dict):
    await _enable("marketplace", "marketplace.selling", "subscriptions")
    card = await _card(client, user)
    await fund_card(card["id"], "30.00")
    mid = await _seller(client, admin, business_user)
    p = await _product(client, admin, business_user, mid, card["currency"], kind="subscription", price="20.00")
    sub = (await _buy(client, user, p["plan_id"], card["id"], mandate=True)).json()["subscription"]
    url = f"/api/subscriptions/{sub['id']}/wallet"
    stranger = await signup(client)
    assert (await client.post(url, json={"walletId": stranger["card_id"]}, headers=user["headers"])).status_code in (400, 403, 404)
    cards = (await client.get("/api/cards", headers=user["headers"])).json()
    other_ccy = next((c for c in cards if c["currency"] != card["currency"]), None)
    if other_ccy is not None:
        r = await client.post(url, json={"walletId": other_ccy["id"]}, headers=user["headers"])
        assert r.status_code in (400, 409), r.text  # a USD wallet can't pay a ZAR subscription
    r = await client.post(url, json={"walletId": card["id"]}, headers=user["headers"])
    assert r.status_code == 200 and r.json()["walletId"] == card["id"], r.text
    assert (await client.post(url, json={"walletId": card["id"]}, headers=stranger["headers"])).status_code == 404


async def test_trade_payment_cancel_is_own_and_open_only(client: AsyncClient):
    owner, mid = await _supplier(client)
    buyer, other = await _verified(client), await _verified(client)
    before = await card_balance(buyer["card_id"])
    inv = await _invoice(client, owner, mid, qty="1", price="6000")  # above the Tier 1 day limit: waits for documents
    r = await _pay_invoice(client, buyer, inv)
    assert r.status_code == 201 and r.json()["status"] == "pending_documents", r.text
    tp = r.json()["id"]
    assert (await client.post(f"/api/trade-payments/{tp}/cancel", headers=other["headers"])).status_code == 404
    r = await client.post(f"/api/trade-payments/{tp}/cancel", headers=buyer["headers"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
    assert (await client.post(f"/api/trade-payments/{tp}/cancel", headers=buyer["headers"])).status_code == 409
    assert await card_balance(buyer["card_id"]) == before  # nothing had moved yet


async def test_card_dispute_withdraw_is_own_and_final(client: AsyncClient, admin: dict):
    u = await card_holder(client, fund="200.00")
    a = await authorize(client, u["card"], "30.00")
    await clear(client, u["card"], a["authorizationId"], "30.00")
    async with get_session_factory()() as db:
        from app.models.cards import CardClearing

        clearing = (await db.execute(select(CardClearing).where(CardClearing.issued_card_id == u["card"].id))).scalar_one()
    d = (await client.post(f"/api/issued-cards/{u['card'].id}/disputes", json={"clearingId": str(clearing.id),
                                                                               "reason": "not_received"},
                           headers=u["headers"])).json()
    stranger = await card_holder(client, fund=None)
    url = f"/api/issued-cards/{u['card'].id}/disputes/{d['id']}/withdraw"
    assert (await client.post(url, headers=stranger["headers"])).status_code == 404
    r = await client.post(url, headers=u["headers"])
    assert r.status_code == 200 and r.json()["status"] == "withdrawn", r.text
    r = await client.post(f"/api/admin/cards/disputes/{d['id']}", json={"outcome": "won"}, headers=admin["headers"])
    assert r.status_code == 409  # a withdrawn dispute can't be won (no credit)
    assert await card_balance(u["card_id"]) == Decimal("170.00")
    await assert_ledger_consistent()


async def test_link_paid_by_stitch_bank_transfer_is_credited_once(client: AsyncClient, stitch_sandbox):  # noqa: F811
    owner = await signup(client)
    link = (await client.post("/api/payment-links", json={"amount": "80.00"}, headers=owner["headers"])).json()
    other_link = (await client.post("/api/payment-links", json={"amount": "5.00"}, headers=owner["headers"])).json()
    r = await client.post(f"/api/payment-links/{link['id']}/pay-stitch", json={"payerName": "Naledi", "amount": "80.00"})
    assert r.status_code == 200, r.text
    pr = r.json()["paymentRequestId"]
    verify = lambda lid: client.post(f"/api/payment-links/{lid}/pay-stitch/verify",  # noqa: E731
                                     json={"paymentRequestId": pr})
    stitch_sandbox["result"] = ("pending", None)
    r = await verify(link["id"])
    assert r.status_code == 200 and r.json()["status"] != "completed"  # bank hasn't paid: nothing credited
    assert (await client.get(f"/api/payment-links/{link['id']}")).json()["amountPaid"] in ("0.00", "0")
    assert (await verify(other_link["id"])).status_code == 404  # one link's payment can't pay another
    stitch_sandbox["result"] = ("completed", None)
    assert (await verify(link["id"])).json()["status"] == "completed"
    assert (await verify(link["id"])).json()["status"] == "completed"  # replayed: no second credit
    got = (await client.get(f"/api/payment-links/{link['id']}")).json()
    assert got["status"] == "paid" and got["amountPaid"] in ("80.00", "80")
    received = await card_balance(owner["card_id"])
    assert Decimal("70.00") < received <= Decimal("80.00")  # once, less any bank-collection fee
    await assert_ledger_consistent()


async def test_card_payments_list_shows_disputes_and_is_own_only(client: AsyncClient):
    u = await card_holder(client, fund="100.00")
    a = await authorize(client, u["card"], "12.00")
    await clear(client, u["card"], a["authorizationId"], "12.00")
    pays = (await client.get(f"/api/issued-cards/{u['card'].id}/payments", headers=u["headers"])).json()
    assert len(pays) == 1 and pays[0]["amount"] == "12.00" and pays[0]["dispute"] is None and "not_received" in pays[0]["disputeReasons"]
    r = await client.post(f"/api/issued-cards/{u['card'].id}/disputes", json={"clearingId": pays[0]["clearingId"],
                                                                              "reason": "duplicate"}, headers=u["headers"])
    assert r.status_code == 201, r.text
    pays = (await client.get(f"/api/issued-cards/{u['card'].id}/payments", headers=u["headers"])).json()
    assert pays[0]["dispute"]["status"] == "opened"
    stranger = await card_holder(client, fund=None)
    assert (await client.get(f"/api/issued-cards/{u['card'].id}/payments", headers=stranger["headers"])).status_code == 404
