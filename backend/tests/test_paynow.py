"""Paynow (Zimbabwe): hash rule from Paynow's docs, top-ups and payment-link payments against a fake Paynow
that signs like the real one, forged / mismatched / cancelled updates, and the production safety switch."""
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.integrations import paynow as pn
from tests.conftest import set_test_pin, unique_email, unique_phone, unique_username
from tests.test_commerce import _balance, _card, _enable, _sql

pytestmark = pytest.mark.asyncio

KEY = "3e9fed89-60e1-4ce5-ab6e-6b1eb2d4f977"  # gitleaks:allow (Paynow's public docs example key, used as a test vector; not a credential)


def test_hash_matches_paynow_docs_vector():
    # developers.paynow.co.zw/docs/paynow/generating_hash/ — expected hash begins 2A033FC3.
    values = ["1201", "TEST REF", "99.99", "A test ticket transaction", "http://www.google.com/search?q=returnurl",
              "http://www.google.com/search?q=resulturl", "Message"]
    h = pn.make_hash(values, KEY)
    assert len(h) == 128 and h.startswith("2A033FC3")
    signed = pn.sign([("a", "1"), ("b", "x y")], KEY)
    assert pn.verify(pn.parse(urlencode(signed)), KEY)
    assert not pn.verify(pn.parse(urlencode([*signed[:-1], ("hash", "0" * 128)])), KEY)


class FakePaynow:
    """Answers like Paynow: signed form bodies; remembers each transaction's status for polling."""

    def __init__(self):
        self.tx: dict[str, dict] = {}
        self.requests: list[tuple[str, dict]] = []

    def body(self, fields: list[tuple[str, str]]) -> str:
        return urlencode(pn.sign(fields, KEY))

    async def post(self, url: str, fields):
        data = dict(fields or [])
        self.requests.append((url, data))
        if fields:  # the request itself must be correctly signed
            assert pn.verify(list(fields), KEY), "BukkaPay sent a badly signed request"
        if url in (pn.INITIATE_URL, pn.REMOTE_URL):
            if data.get("phone") == "0774444444":
                return "status=Error&error=Insufficient+balance"
            ref = data["reference"]
            poll = f"https://www.paynow.co.zw/Interface/CheckPayment/?guid={ref}"
            self.tx[poll] = {"reference": ref, "amount": data["amount"], "status": "Sent"}
            out = [("status", "Ok")]
            if url == pn.INITIATE_URL:
                out.append(("browserurl", f"https://www.paynow.co.zw/Payment/ConfirmPayment/{ref}"))
            out += [("pollurl", poll), ("paynowreference", "PN" + ref[-6:])]
            if data.get("method") == "innbucks":
                out += [("authorizationcode", "123456789"), ("authorizationexpires", "5-Dec-2026 10:00")]
            return self.body(out)
        t = self.tx[url]  # poll
        return self.body([("reference", t["reference"]), ("paynowreference", "PN" + t["reference"][-6:]),
                          ("amount", t["amount"]), ("status", t["status"]), ("pollurl", url)])

    def set(self, reference: str, status: str, amount: str | None = None):
        for t in self.tx.values():
            if t["reference"] == reference:
                t["status"] = status
                if amount:
                    t["amount"] = amount

    def update_body(self, reference: str) -> str:
        poll, t = next((p, t) for p, t in self.tx.items() if t["reference"] == reference)
        return self.body([("reference", reference), ("amount", t["amount"]), ("paynowreference", "PN1"),
                          ("pollurl", poll), ("status", t["status"])])


@pytest.fixture
async def paynow(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "paynow_mode", "test")
    monkeypatch.setattr(s, "paynow_integration_id", "1201")
    monkeypatch.setattr(s, "paynow_integration_key", KEY)
    monkeypatch.setattr(s, "paynow_auth_email", "merchant@example.com")
    fake = FakePaynow()
    monkeypatch.setattr(pn, "_post", fake.post)
    await _enable("provider.zimbabwe_psp")
    await _sql("INSERT INTO payment_providers (code, name, provider_type, country_code, currencies, methods, mode, "
               "status, webhook_status, limits) VALUES ('paynow', 'Paynow (Zimbabwe)', 'psp', 'ZW', '[\"USD\"]', "
               "'[\"mobile_money\"]', 'sandbox', 'active', 'configured', '{}') "
               "ON CONFLICT (code) DO UPDATE SET status='active'")
    await _sql("INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status) "
               "SELECT id, 'ZW', '[\"collect_mobile_money\", \"collect_card\"]', '[\"USD\"]', 'live' "
               "FROM payment_providers WHERE code='paynow' "
               "ON CONFLICT (provider_id, country_code) DO UPDATE SET status='live'")
    from app.db.base import get_session_factory
    from app.models.platform import Country

    async with get_session_factory()() as db:
        before = (await db.get(Country, "ZW")).status
    await _sql("UPDATE countries SET status='pilot' WHERE code='ZW'")  # Zimbabwe open for these tests only
    yield fake
    await _sql("UPDATE countries SET status=:s WHERE code='ZW'", s=before)
    await _sql("UPDATE payment_providers SET status='inactive' WHERE code='paynow'")


async def _zw_user(client: AsyncClient) -> dict:
    r = await client.post("/api/auth/signup", json={
        "name": "Tendai Moyo", "email": unique_email(), "username": unique_username(), "password": "password123",
        "phone": unique_phone("ZW"), "residenceCountry": "ZW", "acceptTerms": True})
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    await set_test_pin(client, headers)
    return {"headers": headers, "user": r.json()["user"]}


async def test_ecocash_topup_credits_once_after_paid(client: AsyncClient, paynow: FakePaynow):
    u = await _zw_user(client)
    card = await _card(client, u)
    assert card["currency"] == "USD"
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "25.00", "method": "ecocash",
                                                            "phone": "+263 77 111 1111"}, headers=u["headers"])
    assert r.status_code == 200, r.text
    ref = r.json()["reference"]
    sent = paynow.requests[-1][1]
    assert sent["phone"] == "0771111111" and sent["method"] == "ecocash" and sent["amount"] == "25.00"
    assert sent["authemail"] == "merchant@example.com"  # test mode: the merchant's login email

    # Still "Sent": nothing credited.
    s = await client.get(f"/api/wallet/topup/paynow/{ref}", headers=u["headers"])
    assert s.json()["status"] == "pending"
    paynow.set(ref, "Paid")
    w = await client.post("/api/webhooks/paynow", content=paynow.update_body(ref),
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert w.status_code == 200 and w.json()["status"] == "completed", w.text
    assert await _balance(client, u, card["id"]) == Decimal("25.00")
    # Replayed update and later polls never credit twice.
    await client.post("/api/webhooks/paynow", content=paynow.update_body(ref),
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert (await client.get(f"/api/wallet/topup/paynow/{ref}", headers=u["headers"])).json()["status"] == "completed"
    assert await _balance(client, u, card["id"]) == Decimal("25.00")


async def test_forged_mismatched_and_cancelled_updates(client: AsyncClient, paynow: FakePaynow):
    u = await _zw_user(client)
    card = await _card(client, u)
    h = u["headers"]
    ref = (await client.post("/api/wallet/topup/paynow", json={"amount": "10.00", "method": "onemoney",
                                                               "phone": "0771111111"}, headers=h)).json()["reference"]
    # Forged update (bad hash): refused.
    pairs = parse_qsl(paynow.update_body(ref))
    forged = urlencode([(k, "PAID" if k == "status" else v) for k, v in pairs])
    assert (await client.post("/api/webhooks/paynow", content=forged,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})).status_code == 401
    # Paid, but a different amount: review, no credit.
    paynow.set(ref, "Paid", amount="1.00")
    assert (await client.get(f"/api/wallet/topup/paynow/{ref}", headers=h)).json()["status"] == "review"
    assert await _balance(client, u, card["id"]) == Decimal("0")

    ref2 = (await client.post("/api/wallet/topup/paynow", json={"amount": "10.00", "method": "ecocash",
                                                                "phone": "0773333333"}, headers=h)).json()["reference"]
    paynow.set(ref2, "Cancelled")
    assert (await client.get(f"/api/wallet/topup/paynow/{ref2}", headers=h)).json()["status"] == "failed"
    # Paynow refuses at initiation: clear error, nothing recorded.
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "10.00", "method": "ecocash",
                                                            "phone": "0774444444"}, headers=h)
    assert r.status_code == 502 and "Insufficient balance" in r.json()["error"]
    # InnBucks returns a code to show the customer.
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "5.00", "method": "innbucks",
                                                            "phone": "0771111111"}, headers=h)
    assert r.json()["innbucks"]["code"] == "123456789"


async def test_gates(client: AsyncClient, paynow: FakePaynow, user: dict, monkeypatch):
    # Not a Zimbabwe resident.
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "5.00", "method": "ecocash",
                                                            "phone": "0771111111"}, headers=user["headers"])
    assert r.status_code == 403
    u = await _zw_user(client)
    # Bad number.
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "5.00", "method": "ecocash", "phone": "12345"},
                          headers=u["headers"])
    assert r.status_code == 400
    # Flag off.
    await _sql("UPDATE feature_flags SET status='disabled' WHERE key='provider.zimbabwe_psp'")
    r = await client.post("/api/wallet/topup/paynow", json={"amount": "5.00", "method": "ecocash",
                                                            "phone": "0771111111"}, headers=u["headers"])
    assert r.status_code == 403
    # Test mode is never used in production.
    monkeypatch.setattr(get_settings(), "env", "production")
    assert pn.mode() == "off"


async def test_contribution_paid_by_ecocash_reaches_organiser(client: AsyncClient, paynow: FakePaynow):
    organiser = await _zw_user(client)
    card = await _card(client, organiser)
    from datetime import UTC, datetime, timedelta

    c = (await client.post("/api/campaigns", json={
        "title": "Funeral of Mbuya Moyo", "campaignType": "funeral", "currency": "USD",
        "endDate": (datetime.now(UTC) + timedelta(days=7)).isoformat()}, headers=organiser["headers"])).json()
    link = (await client.get(f"/api/payment-links/{c['linkId']}")).json()
    assert link["paynow"] and {"ecocash", "web"} <= {m["value"] for m in link["paynow"]["methods"]}
    r = await client.post(f"/api/payment-links/{c['linkId']}/pay-paynow", json={
        "method": "ecocash", "amount": "20.00", "phone": "0771111111", "payerName": "Rudo", "payerEmail": "r@example.com"})
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    paynow.set(ref, "Paid")
    assert (await client.get(f"/api/paynow/{ref}")).json()["status"] == "completed"
    assert await _balance(client, organiser, card["id"]) > Decimal("0")
    mine = (await client.get(f"/api/campaigns/{c['id']}", headers=organiser["headers"])).json()
    assert mine["raisedTotal"] == "20.00" and mine["contributionsList"][0]["method"] == "ecocash"

    # Card page flow returns Paynow's page address.
    r = await client.post(f"/api/payment-links/{c['linkId']}/pay-paynow", json={
        "method": "web", "amount": "5.00", "payerName": "Guest"})
    assert r.status_code == 201 and r.json()["redirectUrl"].startswith("https://www.paynow.co.zw/")
    # Money that arrives after the campaign closed goes to review, not lost and not credited.
    await client.post(f"/api/campaigns/{c['id']}/close", headers=organiser["headers"])
    paynow.set(r.json()["reference"], "Paid")
    assert (await client.get(f"/api/paynow/{r.json()['reference']}")).json()["status"] == "review"


async def test_double_tap_on_the_pay_page_starts_one_payment(client: AsyncClient, paynow: FakePaynow):
    organiser = await _zw_user(client)
    from datetime import UTC, datetime, timedelta

    c = (await client.post("/api/campaigns", json={
        "title": "Church roof fund", "campaignType": "church", "currency": "USD",
        "endDate": (datetime.now(UTC) + timedelta(days=7)).isoformat()}, headers=organiser["headers"])).json()
    body = {"method": "ecocash", "amount": "10.00", "phone": "0771111111", "payerName": "Rudo", "payerEmail": "r@example.com"}
    key = {"Idempotency-Key": "attempt-123"}
    first = await client.post(f"/api/payment-links/{c['linkId']}/pay-paynow", json=body, headers=key)
    second = await client.post(f"/api/payment-links/{c['linkId']}/pay-paynow", json=body, headers=key)
    assert first.status_code == 201 and second.status_code == 201
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert first.json()["reference"] == second.json()["reference"]
    started = [u for u, d in paynow.requests if u == pn.REMOTE_URL]
    assert len(started) == 1  # Paynow asked once: the payer gets one prompt


def test_fake_paynow_base_is_ignored_in_production(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "paynow_api_base", "http://localhost:4010")
    assert pn.initiate_url() == "http://localhost:4010/interface/initiatetransaction"
    assert pn._is_paynow_url("http://localhost:4010/Interface/CheckPayment/?guid=x")
    monkeypatch.setattr(s, "env", "production")
    assert pn.initiate_url() == "https://www.paynow.co.zw/interface/initiatetransaction"
    assert not pn._is_paynow_url("http://localhost:4010/Interface/CheckPayment/?guid=x")
