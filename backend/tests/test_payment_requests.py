"""Payment requests over HTTP: request → pay (PIN, the payer's wallet, once), cancel by the requester only, decline by
the asked payer only, wrong payer / own request / wrong currency / expired refused, and a cancel racing a payment
never overwrites PAID (the row is locked by both)."""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import update

from app.db.base import get_session_factory
from app.models.misc import PaymentRequest
from tests.conftest import TEST_PIN, fund_card
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup


async def _request(client, requester, payer=None, amount="50.00", **over) -> dict:
    body = {"amount": amount, "currency": "ZAR", "description": "Lunch", **over}
    if payer is not None:
        body["payer"] = payer["user"]["walletId"]
    r = await client.post("/api/payment-requests", json=body, headers=requester["headers"])
    assert r.status_code == 201, r.text
    return r.json()


async def _pay(client, payer, rid, card_id=None, pin=TEST_PIN):
    return await client.post(f"/api/payment-requests/{rid}/pay", json={"fromCardId": card_id or payer["card_id"], "pin": pin},
                             headers={**payer["headers"], "Idempotency-Key": uuid.uuid4().hex})


async def test_pay_once_with_pin_and_money_moves(client: AsyncClient):
    requester, payer = await signup(client, "ZA"), await signup(client, "ZA")
    await fund_card(payer["card_id"], "200.00")
    req = await _request(client, requester, payer, "75.00")
    assert (await _pay(client, payer, req["id"], pin="0000")).status_code in (400, 401, 403)  # wrong PIN
    assert await card_balance(payer["card_id"]) == Decimal("200.00")
    r = await _pay(client, payer, req["id"])
    assert r.status_code == 200, r.text
    assert await card_balance(payer["card_id"]) == Decimal("125.00")
    assert await card_balance(requester["card_id"]) == Decimal("75.00")
    again = await _pay(client, payer, req["id"])
    assert again.status_code == 409  # paid once only
    assert await card_balance(payer["card_id"]) == Decimal("125.00")
    got = (await client.get(f"/api/payment-requests/{req['id']}")).json()
    assert got["status"] == "paid"
    await assert_ledger_consistent()


async def test_only_the_asked_payer_pays_or_declines_and_only_the_requester_cancels(client: AsyncClient):
    requester, payer, stranger = (await signup(client, "ZA") for _ in range(3)) if False else (
        await signup(client, "ZA"), await signup(client, "ZA"), await signup(client, "ZA"))
    await fund_card(stranger["card_id"], "100.00")
    req = await _request(client, requester, payer)
    assert (await _pay(client, stranger, req["id"])).status_code == 403  # sent to someone else
    assert await card_balance(stranger["card_id"]) == Decimal("100.00")
    own = await _pay(client, requester, req["id"])
    assert own.status_code in (400, 403)  # can't pay your own request
    assert (await client.post(f"/api/payment-requests/{req['id']}/cancel", headers=payer["headers"])).status_code == 404
    assert (await client.post(f"/api/payment-requests/{req['id']}/decline", headers=stranger["headers"])).status_code == 404
    r = await client.post(f"/api/payment-requests/{req['id']}/decline", headers=payer["headers"])
    assert r.status_code == 200 and r.json()["status"] == "declined", r.text
    assert (await client.post(f"/api/payment-requests/{req['id']}/cancel", headers=requester["headers"])).status_code == 409
    assert (await _pay(client, payer, req["id"])).status_code == 409  # declined: can't be paid

    req2 = await _request(client, requester, payer)
    r = await client.post(f"/api/payment-requests/{req2['id']}/cancel", headers=requester["headers"])
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


async def test_wrong_currency_and_expired_are_refused(client: AsyncClient):
    requester, payer = await signup(client, "ZA"), await signup(client, "ZA")
    await fund_card(payer["card_id"], "100.00")
    req = await _request(client, requester, payer, currency="USD")
    r = await _pay(client, payer, req["id"])  # the payer's ZAR wallet can't pay a USD request
    assert r.status_code == 400 and "USD" in r.json()["error"]
    req2 = await _request(client, requester, payer)
    async with get_session_factory()() as db:
        await db.execute(update(PaymentRequest).where(PaymentRequest.id == uuid.UUID(req2["id"]))
                         .values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()
    assert (await _pay(client, payer, req2["id"])).status_code == 410
    assert await card_balance(payer["card_id"]) == Decimal("100.00")


async def test_cancel_racing_a_payment_never_overwrites_paid(client: AsyncClient):
    """Deterministic interleaving with two real sessions: the payment holds the row (uncommitted) while the requester
    cancels. The cancel must wait for the lock and then see PAID, not overwrite it after the money moved."""
    from app.core.errors import ApiError
    from app.services import misc_service

    requester, payer = await signup(client, "ZA"), await signup(client, "ZA")
    await fund_card(payer["card_id"], "100.00")
    req = await _request(client, requester, payer, "10.00")
    payer_id, requester_id = uuid.UUID(payer["user"]["id"]), uuid.UUID(requester["user"]["id"])
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import get_settings

    # B gets its own engine: a separate connection, so the two transactions really overlap.
    other = create_async_engine(get_settings().sqlalchemy_database_url)
    async with get_session_factory()() as a, async_sessionmaker(other, expire_on_commit=False)() as b:
        await misc_service.pay_payment_request(a, req["id"], payer_id, from_card_id=payer["card_id"])  # row locked

        async def cancel():
            try:
                await misc_service.cancel_payment_request(b, req["id"], requester_id)
                await b.commit()
                return "cancelled"
            except ApiError as e:
                await b.rollback()
                return e.status_code

        task = asyncio.create_task(cancel())
        await asyncio.sleep(0.5)  # the cancel is now waiting on the payment's lock
        await a.commit()
        outcome = await asyncio.wait_for(task, timeout=20)
    await other.dispose()
    assert outcome == 409, outcome  # it saw PAID once the payment committed
    got = (await client.get(f"/api/payment-requests/{req['id']}")).json()
    assert got["status"] == "paid"
    assert await card_balance(requester["card_id"]) == Decimal("10.00")
    await assert_ledger_consistent()
