"""Rain Visa cards (sandbox): issued on the IB (USD) wallet, real-time authorisation
holds through /webhooks/rain/authorize, settlement and reversal, the IB/LB debit
toggle, and revenue streams (card FX, interchange) in the ledger."""

import json
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.cards import issuers
from app.cards import service as card_service
from app.core.config import get_settings
from app.db.base import get_session_factory
from app.models.cards import CardAuthorization, IssuedCard
from tests.conftest import TEST_PIN, fund_card
from tests.test_cards import core_wallet_id
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup
from tests.test_trade import _rate

RAIN = issuers.by_code("rain")


@pytest.fixture
def rain(monkeypatch):
    monkeypatch.setattr(get_settings(), "card_issuer", "rain")
    monkeypatch.setattr(get_settings(), "rain_env", "sandbox")


async def _rain_card_holder(client: AsyncClient, fund_usd: str | None = "100.00") -> dict:
    u = await signup(client, kyc_level=2)
    u["local_card_id"] = u["card_id"]
    u["card_id"] = await core_wallet_id(u["user"]["id"])
    async with get_session_factory()() as db:
        card = await card_service.issue_for_wallet(db, uuid.UUID(u["card_id"]))
        await db.commit()
    assert card.issuer == "rain" and card.status == "active" and card.billing_currency == "USD"
    assert card.issuer_card_id.startswith("rain_")
    if fund_usd:
        await fund_card(u["card_id"], fund_usd)
    u["card"] = card
    return u


async def _post(client, path: str, payload: dict) -> dict:
    body = json.dumps(payload).encode()
    r = await client.post(path, content=body, headers={"X-Card-Issuer-Signature": issuers.sign(RAIN, body)})
    assert r.status_code == 200, r.text
    return r.json()


async def _authorize(client, card: IssuedCard, amount: str, **extra) -> dict:
    payload = {"authorizationId": extra.pop("auth_id", "rauth_" + uuid.uuid4().hex[:12]),
               "cardId": card.issuer_card_id, "amount": amount, "currency": "USD", "merchantName": "Takealot",
               "merchantMcc": "5411", "merchantCountry": "ZA", "channel": "online", **extra}
    return {**await _post(client, "/webhooks/rain/authorize", payload), "authorizationId": payload["authorizationId"]}


async def test_rain_card_payment_hold_settle_and_reverse(client: AsyncClient, rain):
    u = await _rain_card_holder(client)
    a = await _authorize(client, u["card"], "25.00")
    assert a["approved"] is True, a
    assert await card_balance(u["card_id"]) == Decimal("75.00")  # held from the IB wallet
    cards = (await client.get("/api/cards", headers=u["headers"])).json()
    ib = next(c for c in cards if c["walletType"] == "core_usd")
    assert Decimal(ib["held"]) == Decimal("25.00") and Decimal(ib["available"]) == Decimal("75.00")

    settle = {"eventId": "evt_" + uuid.uuid4().hex, "transactionId": "rtx_" + uuid.uuid4().hex[:10],
              "authorizationId": a["authorizationId"], "cardId": u["card"].issuer_card_id, "amount": "25.00",
              "currency": "USD", "final": True}
    assert (await _post(client, "/webhooks/rain/settlement", settle))["status"] == "processed"
    assert (await _post(client, "/webhooks/rain/settlement", settle))["status"] == "duplicate"  # Rain retries
    assert await card_balance(u["card_id"]) == Decimal("75.00")

    b = await _authorize(client, u["card"], "10.00")
    assert b["approved"] and await card_balance(u["card_id"]) == Decimal("65.00")
    rev = await _post(client, "/webhooks/rain/reversal",
                      {"eventId": "evt_" + uuid.uuid4().hex, "authorizationId": b["authorizationId"]})
    assert rev["status"] == "processed", rev
    assert await card_balance(u["card_id"]) == Decimal("75.00")
    await assert_ledger_consistent()


async def test_rain_declines_cleanly_and_rejects_forged_calls(client: AsyncClient, rain):
    u = await _rain_card_holder(client, fund_usd="5.00")
    a = await _authorize(client, u["card"], "50.00")
    assert a["approved"] is False and a["declineReason"] == "insufficient_funds"
    body = json.dumps({"authorizationId": "x", "cardId": u["card"].issuer_card_id, "amount": "1.00",
                       "currency": "USD"}).encode()
    r = await client.post("/webhooks/rain/authorize", content=body, headers={"X-Card-Issuer-Signature": "t=1,v1=bad"})
    assert r.status_code == 401  # forged: refused outright, nothing held


async def test_rain_debit_toggle_pays_from_lb_wallet(client: AsyncClient, rain):
    await _rate("ZAR", "USD", "0.055000", "2.00")
    u = await _rain_card_holder(client, fund_usd=None)
    await fund_card(u["local_card_id"], "1000.00")
    r = await client.post(f"/api/issued-cards/{u['card'].id}/active-wallet",
                          json={"walletId": u["local_card_id"], "pin": TEST_PIN}, headers=u["headers"])
    assert r.status_code == 200, r.text
    a = await _authorize(client, u["card"], "11.00")
    assert a["approved"] is True, a
    async with get_session_factory()() as db:
        auth = (await db.execute(select(CardAuthorization).where(
            CardAuthorization.issuer_authorization_id == a["authorizationId"]))).scalar_one()
    assert auth.wallet_currency == "ZAR" and auth.wallet_amount > Decimal("200.00")  # $11 at R18.18 + spread
    assert await card_balance(u["local_card_id"]) == Decimal("1000.00") - auth.wallet_amount
    await assert_ledger_consistent()


async def test_rain_card_only_on_usd(client: AsyncClient, rain):
    with pytest.raises(issuers.IssuerUnavailable):
        await RAIN.create_card(holder_name="A", reference="r", currency="ZAR", form="virtual")


async def test_rain_refuses_in_production_without_live_api(monkeypatch):
    monkeypatch.setattr(get_settings(), "rain_env", "production")
    monkeypatch.setattr(get_settings(), "rain_api_key", None)
    with pytest.raises(issuers.IssuerUnavailable):
        await RAIN.create_card(holder_name="A", reference="r", currency="USD", form="virtual")


async def test_rain_refund_credits_once_and_forged_refunds_are_refused(client: AsyncClient, rain):
    u = await _rain_card_holder(client)
    a = await _authorize(client, u["card"], "30.00")
    await _post(client, "/webhooks/rain/settlement", {
        "eventId": "evt_" + uuid.uuid4().hex, "transactionId": "rtx_" + uuid.uuid4().hex[:10],
        "authorizationId": a["authorizationId"], "cardId": u["card"].issuer_card_id, "amount": "30.00",
        "currency": "USD", "final": True})
    assert await card_balance(u["card_id"]) == Decimal("70.00")
    refund = {"eventId": "evt_" + uuid.uuid4().hex, "transactionId": "rfd_" + uuid.uuid4().hex[:10],
              "cardId": u["card"].issuer_card_id, "amount": "12.00", "currency": "USD", "merchantName": "Takealot"}
    body = json.dumps(refund).encode()
    r = await client.post("/webhooks/rain/refund", content=body, headers={"X-Card-Issuer-Signature": "t=1,v1=forged"})
    assert r.status_code == 401  # nobody can mint a refund
    assert await card_balance(u["card_id"]) == Decimal("70.00")
    assert (await _post(client, "/webhooks/rain/refund", refund))["status"] == "processed"
    assert (await _post(client, "/webhooks/rain/refund", refund))["status"] == "duplicate"  # Rain retries
    assert await card_balance(u["card_id"]) == Decimal("82.00")  # credited once
    await assert_ledger_consistent()
