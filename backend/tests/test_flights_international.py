"""International flights: worldwide airports, return trips (airline API), paying a EUR fare from the
USD wallet with the conversion as FX revenue, and the refund going back to the wallet that paid."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.integrations import flights as fl
from tests.conftest import TEST_PIN, fund_card
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup
from tests.test_trade import _rate
from tests.test_yellowcard import _no_market_mids, _wallets

OUT = datetime.now(UTC).replace(microsecond=0) + timedelta(days=20)
BACK = OUT + timedelta(days=10)


def _seg(o, d, at, num):
    return {"origin": {"iata_code": o}, "destination": {"iata_code": d}, "departing_at": at.isoformat(),
            "arriving_at": (at + timedelta(hours=11)).isoformat(),
            "marketing_carrier": {"iata_code": "BA", "name": "British Airways"},
            "marketing_carrier_flight_number": num}


OFFER = {
    "id": "off_123", "total_amount": "900.00", "total_currency": "EUR",
    "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    "owner": {"name": "British Airways", "iata_code": "BA"},
    "passengers": [{"id": "pas_1", "type": "adult"}], "conditions": {"refund_before_departure": {"allowed": True}},
    "slices": [{"origin": {"iata_code": "JNB"}, "destination": {"iata_code": "LHR"}, "duration": "PT11H",
                "segments": [_seg("JNB", "LHR", OUT, "56")]},
               {"origin": {"iata_code": "LHR"}, "destination": {"iata_code": "JNB"}, "duration": "PT11H",
                "segments": [_seg("LHR", "JNB", BACK, "57")]}],
}


@pytest.fixture
def duffel(monkeypatch):
    async def fake_call(self, method, path, body=None, params=None):
        if path == "/air/offer_requests":
            assert len(body["data"]["slices"]) == 2  # a return trip asks for both ways
            return {"offers": [OFFER]}
        if path.startswith("/air/offers/"):
            return {**OFFER, "cabin_class": "economy"}
        if path == "/air/orders":
            return {"id": "ord_1", "booking_reference": "BA7XQ2"}
        if path == "/air/order_cancellations":
            return {"id": "ore_1", "refund_amount": "900.00"}
        if path.endswith("/actions/confirm"):
            return {"refund_amount": "900.00"}
        if path == "/places/suggestions":
            return [{"type": "airport", "iata_code": "LGB", "name": "Long Beach", "city_name": "Long Beach",
                     "iata_country_code": "US"}]
        raise AssertionError(path)

    monkeypatch.setattr(get_settings(), "duffel_access_token", "duffel_test_x")
    monkeypatch.setattr(fl.DuffelProvider, "_call", fake_call)


def _traveller(expires: datetime) -> dict:
    return {"title": "ms", "givenName": "Ama", "familyName": "Mensah", "bornOn": "1990-04-02", "gender": "f",
            "email": "ama@example.com", "phone": "+27821234567",
            "document": {"number": "M1234567", "issuingCountry": "ZA", "expiresOn": expires.date().isoformat()}}


async def _setup(client: AsyncClient) -> tuple[dict, dict, dict]:
    await _no_market_mids()
    await _rate("USD", "EUR", "0.900000", "0")
    u = await signup(client, kyc_level=2)
    w = await _wallets(client, u)
    await fund_card(w["core_usd"]["id"], "2000.00")
    r = await client.get("/api/travel/flights/search", params={
        "origin": "JNB", "destination": "LHR", "date": OUT.date().isoformat(),
        "returnDate": BACK.date().isoformat()}, headers=u["headers"])
    assert r.status_code == 200, r.text
    offer = next(o for o in r.json() if o["provider"] == "duffel")
    return u, w, offer


async def test_world_airports_and_live_airport_search(client: AsyncClient, duffel):
    u = await signup(client, kyc_level=2)
    names = {a["iata"] for a in (await client.get("/api/travel/airports", params={"q": "tokyo"},
                                                  headers=u["headers"])).json()}
    assert {"NRT", "HND"} <= names
    live = (await client.get("/api/travel/airports", params={"q": "long beach"}, headers=u["headers"])).json()
    assert any(a["iata"] == "LGB" for a in live)


async def test_return_trip_in_eur_paid_from_usd_then_refunded(client: AsyncClient, duffel):
    u, w, offer = await _setup(client)
    assert offer["currency"] == "EUR" and offer["returnSegments"][0]["origin"] == "LHR"
    q = (await client.get("/api/travel/flights/pay-quote", params={"amount": "900.00", "currency": "EUR",
                                                                   "walletId": w["core_usd"]["id"]},
                          headers=u["headers"])).json()
    assert q["currency"] == "USD" and Decimal(q["amount"]) > Decimal("1000")  # 900 / 0.9, plus the conversion

    r = await client.post("/api/travel/flights/book", json={
        "offerId": offer["id"], "fromCardId": w["core_usd"]["id"], "pin": TEST_PIN, "adults": 1,
        "travellers": [_traveller(BACK + timedelta(days=400))]}, headers=u["headers"])
    assert r.status_code == 201, r.text
    booking = r.json()
    meta = booking.get("metadata") or booking.get("meta")
    assert booking["currency"] == "EUR" and meta["tripType"] == "return"
    paid = Decimal(meta["paidFrom"]["amount"])
    assert paid == Decimal(q["amount"])
    assert await card_balance(w["core_usd"]["id"]) == Decimal("2000.00") - paid

    r = await client.post(f"/api/travel/flights/bookings/{booking['id']}/cancel", headers=u["headers"])
    assert r.status_code == 200, r.text
    assert await card_balance(w["core_usd"]["id"]) == Decimal("2000.00")  # every dollar back, in USD
    await assert_ledger_consistent()


async def test_passport_must_outlast_the_return_flight(client: AsyncClient, duffel):
    u, w, offer = await _setup(client)
    r = await client.post("/api/travel/flights/book", json={
        "offerId": offer["id"], "fromCardId": w["core_usd"]["id"], "pin": TEST_PIN, "adults": 1,
        "travellers": [_traveller(OUT + timedelta(days=3))]}, headers=u["headers"])
    assert r.status_code == 400 and "return" in r.json()["error"]
