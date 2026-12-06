"""Yellow Card top-ups (auto-convert to USD by default) and bank withdrawals, on the
mock Yellow Card API with signed webhooks; plus LB <-> IB moves with a fee on top."""

import json
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.integrations import yellowcard as yc
from app.ledger import chart
from app.models.ledger import FundingRequest, WithdrawalRequest
from app.models.platform import PaymentProvider, ProviderCountry
from tests.conftest import TEST_PIN, fund_card
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup
from tests.test_trade import _rate


@pytest.fixture
async def yc_live():
    """An admin marked Yellow Card live in ZA and BW (it ships `contracting`)."""
    async with get_session_factory()() as db:
        pid = (await db.execute(select(PaymentProvider.id).where(PaymentProvider.code == "yellowcard"))).scalar_one()
        await db.execute(update(PaymentProvider).where(PaymentProvider.id == pid).values(status="active"))
        await db.execute(update(ProviderCountry).where(ProviderCountry.provider_id == pid).values(status="live"))
        await db.commit()
    yield
    async with get_session_factory()() as db:
        await db.execute(update(PaymentProvider).where(PaymentProvider.id == pid).values(status="inactive"))
        await db.execute(update(ProviderCountry).where(ProviderCountry.provider_id == pid).values(status="contracting"))
        await db.commit()


async def _wallets(client: AsyncClient, u: dict) -> dict:
    cards = (await client.get("/api/cards", headers=u["headers"])).json()
    return {c["walletType"]: c for c in cards}


async def _revenue(name: str, ccy: str) -> Decimal:
    async with get_session_factory()() as db:
        acct = await chart.sys_account(db, name, ccy)
        await db.commit()
        return acct.balance


async def test_banking_options_offer_yellowcard_only_when_live(client: AsyncClient, yc_live, monkeypatch):
    monkeypatch.setattr(get_settings(), "stitch_wallet_rails", False)  # the default; conftest turns it on
    u = await signup(client)
    body = (await client.get("/api/wallet/banking-options", headers=u["headers"])).json()
    top = [o for o in body["topUp"] if o["status"] == "available"]
    assert top and top[0]["provider"] == "yellowcard" and top[0]["route"] == "/api/wallet/topup/yellowcard"
    assert not any(o["provider"] == "stitch" for o in body["topUp"] + body["withdraw"])


async def test_topup_auto_converts_to_usd_with_spread_and_is_idempotent(client: AsyncClient, yc_live, monkeypatch):
    monkeypatch.setattr(get_settings(), "yellowcard_deposit_auto_convert", True)
    u = await signup(client, kyc_level=2)
    fx_before = await _revenue("SYS_REVENUE_FX", "USD")
    r = await client.post("/api/wallet/topup/yellowcard", json={"amount": "1820.00", "channel": "bank"},
                          headers=u["headers"])
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["status"] == "pending" and t["currency"] == "ZAR" and t["creditCurrency"] == "USD"

    async with get_session_factory()() as db:
        f = (await db.execute(select(FundingRequest).where(FundingRequest.reference == t["reference"]))).scalar_one()
    rate = await yc.Client().rate("ZAR")
    usd = (Decimal("1820.00") / rate.buy).quantize(Decimal("0.01"))
    payload = yc.webhook_payload(provider_id=f.provider_reference, sequence_id=f.reference, kind="RECEIVE",
                                 status="complete", amount_usd=usd, local_amount=Decimal("1820.00"))
    raw = json.dumps(payload).encode()
    bad = await client.post("/webhooks/yellowcard", content=raw, headers={"X-YC-Signature": "forged"})
    assert bad.status_code == 401
    for expected in ("processed", "duplicate"):
        r = await client.post("/webhooks/yellowcard", content=raw, headers={"X-YC-Signature": yc.sign_webhook(raw)})
        assert r.status_code == 200 and r.json()["status"] == expected, r.text

    spread = (usd * Decimal("0.02")).quantize(Decimal("0.01"))
    w = await _wallets(client, u)
    assert Decimal(w["core_usd"]["balance"]) == usd - spread
    assert Decimal(w["local_sub"]["balance"]) == Decimal("0.00")
    assert await _revenue("SYS_REVENUE_FX", "USD") - fx_before == spread
    status = (await client.get(f"/api/wallet/topup/yellowcard/{t['reference']}", headers=u["headers"])).json()
    assert status["status"] == "completed" and Decimal(status["credited"]) == usd - spread
    await assert_ledger_consistent()


async def test_topup_can_stay_local(client: AsyncClient, yc_live, monkeypatch):
    monkeypatch.setattr(get_settings(), "yellowcard_deposit_auto_convert", False)
    u = await signup(client, kyc_level=2)
    t = (await client.post("/api/wallet/topup/yellowcard", json={"amount": "500.00"}, headers=u["headers"])).json()
    r = await client.post("/api/dev/yellowcard/simulate", json={"reference": t["reference"]}, headers=u["headers"])
    assert r.status_code == 200 and r.json()["status"] == "processed", r.text
    w = await _wallets(client, u)
    assert Decimal(w["local_sub"]["balance"]) == Decimal("500.00")
    assert Decimal(w["core_usd"]["balance"]) == Decimal("0.00")
    await assert_ledger_consistent()


async def test_failed_topup_credits_nothing(client: AsyncClient, yc_live):
    u = await signup(client, kyc_level=2)
    t = (await client.post("/api/wallet/topup/yellowcard", json={"amount": "500.00"}, headers=u["headers"])).json()
    await client.post("/api/dev/yellowcard/simulate", json={"reference": t["reference"], "status": "failed"},
                      headers=u["headers"])
    status = (await client.get(f"/api/wallet/topup/yellowcard/{t['reference']}", headers=u["headers"])).json()
    assert status["status"] == "failed"
    assert Decimal((await _wallets(client, u))["core_usd"]["balance"]) == Decimal("0.00")


async def _withdraw(client, u, wallet_id, amount="200.00", pin=TEST_PIN):
    return await client.post("/api/wallet/withdraw/yellowcard", json={
        "walletId": wallet_id, "amount": amount, "channel": "bank", "accountNumber": "62001234567",
        "accountName": "Ama Mensah", "networkId": "mock-za-fnb", "bankName": "FNB", "pin": pin,
    }, headers=u["headers"])


async def test_withdraw_from_zar_holds_then_pays_with_flat_fee(client: AsyncClient, yc_live):
    u = await signup(client, kyc_level=2)
    zar = (await _wallets(client, u))["local_sub"]["id"]
    await fund_card(zar, "1000.00")
    fee_before = await _revenue("SYS_REVENUE_WITHDRAWAL_FEES", "ZAR")
    assert (await _withdraw(client, u, zar, pin="0000")).status_code in (400, 401, 403)
    q = (await client.post("/api/wallet/withdraw/yellowcard/quote", json={"walletId": zar, "amount": "200.00"},
                           headers=u["headers"])).json()
    fee = Decimal(q["fee"])  # the admin-configured flat ZA withdrawal fee
    assert fee > 0 and q["rate"] is None and Decimal(q["debit"]) == Decimal("200.00")
    r = await _withdraw(client, u, zar)
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["status"] == "submitted" and Decimal(w["debited"]) == 200 + fee and Decimal(w["fee"]) == fee
    wallet = (await _wallets(client, u))["local_sub"]
    assert Decimal(wallet["balance"]) == 800 - fee and Decimal(wallet["held"]) == 200 + fee

    r = await client.post("/api/dev/yellowcard/simulate", json={"reference": w["reference"]}, headers=u["headers"])
    assert r.json()["status"] == "processed", r.text
    wallet = (await _wallets(client, u))["local_sub"]
    assert Decimal(wallet["balance"]) == 800 - fee and Decimal(wallet["held"]) == Decimal("0.00")
    assert await _revenue("SYS_REVENUE_WITHDRAWAL_FEES", "ZAR") - fee_before == fee
    await assert_ledger_consistent()


async def test_failed_withdrawal_returns_everything(client: AsyncClient, yc_live):
    u = await signup(client, kyc_level=2)
    zar = (await _wallets(client, u))["local_sub"]["id"]
    await fund_card(zar, "300.00")
    w = (await _withdraw(client, u, zar, amount="100.00")).json()
    await client.post("/api/dev/yellowcard/simulate", json={"reference": w["reference"], "status": "failed"},
                      headers=u["headers"])
    assert await card_balance(zar) == Decimal("300.00")
    async with get_session_factory()() as db:
        req = (await db.execute(select(WithdrawalRequest).where(WithdrawalRequest.reference == w["reference"])
                                )).scalar_one()
        assert req.status == "failed"
    await assert_ledger_consistent()


async def test_withdraw_from_usd_converts_at_rate_less_spread(client: AsyncClient, yc_live):
    u = await signup(client, kyc_level=2)
    usd = (await _wallets(client, u))["core_usd"]["id"]
    await fund_card(usd, "100.00")
    q = (await client.post("/api/wallet/withdraw/yellowcard/quote", json={"walletId": usd, "amount": "182.00"},
                           headers=u["headers"])).json()
    assert q["walletCurrency"] == "USD" and q["payoutCurrency"] == "ZAR" and Decimal(q["fee"]) == Decimal("0.60")
    assert Decimal(q["debit"]) > Decimal("10.00")  # R182 at ~R18.1/$ less 2 %
    r = await _withdraw(client, u, usd, amount="182.00")
    assert r.status_code == 200, r.text
    assert await card_balance(usd) == Decimal("100.00") - Decimal(q["total"])
    await client.post("/api/dev/yellowcard/simulate", json={"reference": r.json()["reference"]}, headers=u["headers"])
    await assert_ledger_consistent()


async def test_insufficient_balance_for_withdrawal_plus_fee(client: AsyncClient, yc_live):
    u = await signup(client, kyc_level=2)
    zar = (await _wallets(client, u))["local_sub"]["id"]
    await fund_card(zar, "205.00")
    r = await _withdraw(client, u, zar, amount="200.00")  # 200 + the flat fee > 205
    assert r.status_code == 409 and "Insufficient" in r.json()["error"]


async def test_not_offered_outside_its_countries(client: AsyncClient, yc_live):
    u = await signup(client)
    async with get_session_factory()() as db:
        from app.models.user import User

        await db.execute(update(User).where(User.id == uuid.UUID(u["user"]["id"])).values(residence_country="ZW"))
        await db.commit()
    r = await client.post("/api/wallet/topup/yellowcard", json={"amount": "100.00"}, headers=u["headers"])
    assert r.status_code == 403


async def test_stitch_wallet_routes_retired(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(get_settings(), "stitch_wallet_rails", False)
    u = await signup(client)
    r = await client.post("/api/wallet/topup/stitch", json={"walletCardId": u["card_id"], "amount": "100.00"},
                          headers=u["headers"])
    assert r.status_code == 410


# ─── LB <-> IB moves ────────────────────────────────────────────────────────


async def _no_market_mids():
    """Use the admin pair rate: forget any live-feed mids another test cached."""
    from app.core.redis import get_redis
    from app.services import fx_feed

    await get_redis().delete(fx_feed.MIDS_KEY)


async def test_move_lb_to_ib_charges_fee_on_top_as_revenue(client: AsyncClient):
    await _rate("ZAR", "USD", "0.055000", "0")
    await _no_market_mids()
    u = await signup(client, kyc_level=2)
    w = await _wallets(client, u)
    await fund_card(w["local_sub"]["id"], "1100.00")
    fx_before = await _revenue("SYS_REVENUE_FX", "ZAR")
    q = (await client.post("/api/wallets/move-currency/quote",
                           json={"fromCurrency": "ZAR", "toCurrency": "USD", "amount": "1000.00"},
                           headers=u["headers"])).json()
    assert q["fee"] == "20.00" and q["total"] == "1020.00" and q["receive"] == "55.00", q
    r = await client.post("/api/wallets/move-currency", json={
        "fromCurrency": "ZAR", "toCurrency": "USD", "amount": "1000.00", "expectedReceive": q["receive"],
        "pin": TEST_PIN}, headers=u["headers"])
    assert r.status_code == 200, r.text
    w = await _wallets(client, u)
    assert Decimal(w["local_sub"]["balance"]) == Decimal("80.00")
    assert Decimal(w["core_usd"]["balance"]) == Decimal("55.00")
    assert await _revenue("SYS_REVENUE_FX", "ZAR") - fx_before == Decimal("20.00")
    await assert_ledger_consistent()

    # Not enough left for the amount plus its fee.
    r = await client.post("/api/wallets/move-currency", json={
        "fromCurrency": "ZAR", "toCurrency": "USD", "amount": "80.00", "pin": TEST_PIN}, headers=u["headers"])
    assert r.status_code == 409 and "fee" in r.json()["error"]


async def test_move_ib_to_lb_and_rules(client: AsyncClient):
    await _rate("USD", "ZAR", "18.000000", "0")
    await _no_market_mids()
    u = await signup(client, kyc_level=2)
    usd = (await _wallets(client, u))["core_usd"]["id"]
    await fund_card(usd, "20.00")
    r = await client.post("/api/wallets/move-currency", json={
        "fromCurrency": "USD", "toCurrency": "ZAR", "amount": "10.00", "pin": TEST_PIN}, headers=u["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["fee"] == "0.20" and r.json()["receive"] == "180.00"
    assert await card_balance(usd) == Decimal("9.80")
    # Only between the customer's own LB and IB wallets.
    r = await client.post("/api/wallets/move-currency/quote",
                          json={"fromCurrency": "ZAR", "toCurrency": "BWP", "amount": "10.00"}, headers=u["headers"])
    assert r.status_code == 400
    # The rate moved against them since they confirmed: refused.
    r = await client.post("/api/wallets/move-currency", json={
        "fromCurrency": "USD", "toCurrency": "ZAR", "amount": "1.00", "expectedReceive": "50.00", "pin": TEST_PIN},
        headers=u["headers"])
    assert r.status_code == 409 and "rate changed" in r.json()["error"]
    await assert_ledger_consistent()


# ─── send-abroad rails ──────────────────────────────────────────────────────


async def test_payout_rails_by_country(monkeypatch):
    from app.core.money import Minor
    from app.payouts import rails
    from app.payouts.africa_rails import YellowCardPayoutRail, ZimMomoRail

    assert rails.code_for_country("ZW") == get_settings().payout_rail  # aggregator not connected: default rail
    monkeypatch.setattr(get_settings(), "zim_momo_env", "sandbox")
    assert rails.code_for_country("ZW") == "zim_momo"

    def instruction(country, ccy, method, operator=None, bank=None):
        return rails.PayoutInstruction(
            idempotency_key="po_" + uuid.uuid4().hex, reference="PO-TEST", send=Minor(10000, "ZAR"),
            receive=Minor(5000, ccy),
            beneficiary=rails.Beneficiary(country=country, currency=ccy, method=method, first_name="Tendai",
                                          last_name="Moyo", msisdn="263771234567", operator=operator,
                                          account_number="1234567890", bank_code=bank),
            sender=rails.Sender(user_id="u", full_name="Ama Mensah", country="ZA"))

    yc_rail = YellowCardPayoutRail()  # mock mode
    r = await yc_rail.create_payout(instruction("BW", "BWP", "mobile_wallet", operator="Orange Money"))
    assert r.status == "submitted" and r.provider_reference.startswith("yc-snd-")
    with pytest.raises(rails.RailRejected):
        await yc_rail.create_payout(instruction("ZW", "USD", "mobile_wallet", operator="ecocash"))
    with pytest.raises(rails.RailRejected):
        await yc_rail.create_payout(instruction("BW", "BWP", "bank", bank="Unknown Bank Of Nowhere"))

    monkeypatch.setattr(get_settings(), "zim_momo_env", "mock")
    zim = ZimMomoRail()
    r = await zim.create_payout(instruction("ZW", "USD", "mobile_wallet", operator="ecocash"))
    assert r.provider_reference.startswith("ZWM-")
    with pytest.raises(rails.RailRejected):
        await zim.create_payout(instruction("ZW", "USD", "bank"))


# ─── notifications ──────────────────────────────────────────────────────────


async def test_transfers_notify_both_people_with_a_push(client: AsyncClient):
    from app.models.notification import Notification
    from app.models.platform import OutboxEvent

    a = await signup(client, kyc_level=2)
    b = await signup(client, kyc_level=2)
    await fund_card(a["card_id"], "100.00")
    r = await client.post("/api/transfer", json={"pin": TEST_PIN, "fromCardId": a["card_id"],
                                                 "toUserId": b["user"]["walletId"], "amount": "25.00"},
                          headers=a["headers"])
    assert r.status_code in (200, 201), r.text
    async with get_session_factory()() as db:
        notes = {}
        for who in (a, b):
            notes[who["user"]["id"]] = list((await db.execute(select(Notification).where(
                Notification.user_id == uuid.UUID(who["user"]["id"]), Notification.related_type == "transfer")
            )).scalars())
        ids = [str(n.id) for ns in notes.values() for n in ns]
        queued = (await db.execute(select(OutboxEvent).where(OutboxEvent.topic == "push.notification"))).scalars()
        queued_ids = {e.payload.get("notification_id") for e in queued}
    assert any("Sent" in n.title for n in notes[a["user"]["id"]])
    assert any("Received" in n.title for n in notes[b["user"]["id"]])
    assert set(ids) <= queued_ids  # every transfer notification is pushed


async def test_wallet_move_sends_a_notification(client: AsyncClient):
    from app.models.notification import Notification

    await _rate("ZAR", "USD", "0.055000", "0")
    await _no_market_mids()
    u = await signup(client, kyc_level=2)
    w = await _wallets(client, u)
    await fund_card(w["local_sub"]["id"], "200.00")
    r = await client.post("/api/wallets/move-currency", json={"fromCurrency": "ZAR", "toCurrency": "USD",
                                                              "amount": "100.00", "pin": TEST_PIN},
                          headers=u["headers"])
    assert r.status_code == 200, r.text
    async with get_session_factory()() as db:
        titles = [n.title for n in (await db.execute(select(Notification).where(
            Notification.user_id == uuid.UUID(u["user"]["id"])))).scalars()]
    assert "Moved to your USD wallet" in titles


# ─── Yellow Card unreachable / no answer (network failures) ─────────────────


@pytest.fixture
def yc_network(monkeypatch):
    """Yellow Card in sandbox mode with its HTTP layer replaced: `fail` decides what POST /send does."""
    import httpx

    s = get_settings()
    monkeypatch.setattr(s, "yellowcard_env", "sandbox")
    monkeypatch.setattr(s, "yellowcard_api_key", "test-key")
    monkeypatch.setattr(s, "yellowcard_api_secret", "test-secret")
    state = {"fail": None, "calls": []}
    real_request = httpx.AsyncClient.request

    async def fake_request(self, method, url, **kw):
        if "yellowcard.io" not in str(self.base_url):  # the test client's own calls go through untouched
            return await real_request(self, method, url, **kw)
        state["calls"].append((method, str(url)))
        if state["fail"] == "connect":
            raise httpx.ConnectError("connection refused")
        if state["fail"] == "timeout":
            raise httpx.ReadTimeout("no answer")
        raise AssertionError(f"unexpected Yellow Card call {method} {url}")

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return state


async def test_withdrawal_when_yellow_card_cant_be_reached_returns_the_money(client: AsyncClient, yc_live, yc_network):
    u = await signup(client, kyc_level=2)
    zar = (await _wallets(client, u))["local_sub"]["id"]
    await fund_card(zar, "1000.00")
    yc_network["fail"] = "connect"
    r = await _withdraw(client, u, zar)
    assert r.status_code == 502, r.text  # refused: nothing was delivered to Yellow Card
    assert "couldn't be reached" in r.json()["error"]
    # Nothing left held, nothing taken (the refused attempt is rolled back as a whole).
    wallet = (await _wallets(client, u))["local_sub"]
    assert Decimal(wallet["balance"]) == Decimal("1000.00") and Decimal(wallet["held"]) == Decimal("0.00")
    assert any(m == "POST" and u_.endswith("/business/send") for m, u_ in yc_network["calls"])
    await assert_ledger_consistent()


async def test_withdrawal_with_no_answer_keeps_the_money_held_until_yellow_card_confirms(
        client: AsyncClient, yc_live, yc_network, monkeypatch):
    u = await signup(client, kyc_level=2)
    zar = (await _wallets(client, u))["local_sub"]["id"]
    await fund_card(zar, "1000.00")
    yc_network["fail"] = "timeout"
    r = await _withdraw(client, u, zar)
    # Yellow Card may have paid: never refund on an unknown outcome. Held, pending.
    assert r.status_code == 200, r.text
    w = r.json()
    assert w["status"] == "submitted"
    wallet = (await _wallets(client, u))["local_sub"]
    assert Decimal(wallet["held"]) == Decimal(w["debited"]) and Decimal(wallet["balance"]) == 1000 - Decimal(w["debited"])
    # Yellow Card's signed webhook (its own id + our reference as sequenceId) then reports the failure.
    payload = yc.webhook_payload(provider_id="yc-snd-late", sequence_id=w["reference"], kind="SEND",
                                 status="failed", amount_usd=Decimal("11.00"), local_amount=Decimal("200.00"))
    raw = json.dumps(payload).encode()
    r = await client.post("/webhooks/yellowcard", content=raw, headers={"X-YC-Signature": yc.sign_webhook(raw)})
    assert r.status_code == 200 and r.json()["status"] == "processed", r.text
    wallet = (await _wallets(client, u))["local_sub"]
    assert Decimal(wallet["balance"]) == Decimal("1000.00") and Decimal(wallet["held"]) == Decimal("0.00")
    await assert_ledger_consistent()


async def test_topup_when_yellow_card_cant_be_reached_is_refused_cleanly(client: AsyncClient, yc_live, yc_network):
    u = await signup(client, kyc_level=2)
    yc_network["fail"] = "connect"
    r = await client.post("/api/wallet/topup/yellowcard", json={"amount": "200.00", "channel": "bank"},
                          headers=u["headers"])
    assert r.status_code == 503 and "couldn't be reached" in r.json()["error"]
    async with get_session_factory()() as db:
        assert (await db.execute(select(FundingRequest).where(FundingRequest.user_id == uuid.UUID(u["user"]["id"])))
                ).scalars().all() == []
