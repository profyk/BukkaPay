"""Every country in the world is known, with a flag; only opened ones allow sign-up;
asking to open one needs the danger code."""

import uuid

from httpx import AsyncClient

from app.reference.world import WORLD, flag
from tests.conftest import unique_email, unique_phone, unique_username


def test_world_reference_is_complete():
    assert len(WORLD) >= 249
    for code in ("ZA", "BW", "NG", "KE", "US", "GB", "CN", "IN", "BR", "AU", "FR", "AE"):
        iso3, numeric, name, dial, ccy, region = WORLD[code]
        assert len(iso3) == 3 and numeric.isdigit() and name and dial.startswith("+") and len(ccy) == 3
    assert WORLD["ZA"][3:6] == ("+27", "ZAR", "Africa")
    assert flag("za") == "\U0001F1FF\U0001F1E6" and flag("X") == ""


async def test_public_countries_lists_the_world_with_flags(client: AsyncClient):
    countries = (await client.get("/api/public/countries")).json()
    by_code = {c["code"]: c for c in countries}
    assert len(countries) >= 248  # every country with a currency (not Antarctica)
    assert by_code["US"]["flag"] == flag("US") and by_code["US"]["dialCode"] == "+1"
    assert by_code["US"]["open"] is False and by_code["US"]["status"] == "planned"
    assert by_code["ZA"]["open"] is True  # existing pilot untouched


async def test_signup_only_in_open_countries(client: AsyncClient):
    for country, ok in (("ZA", True), ("US", False), ("GB", False), ("NG", False)):
        r = await client.post("/api/auth/signup", json={
            "name": "World", "email": unique_email(), "username": unique_username(), "password": "password123",
            "phone": unique_phone(country), "residenceCountry": country, "acceptTerms": True})
        assert (r.status_code == 201) is ok, (country, r.text)


async def test_requesting_a_country_unlock_needs_danger_code(client: AsyncClient, admin: dict):
    email = f"net-{uuid.uuid4().hex[:8]}@example.com"
    r = await client.post("/api/admin/admins", json={"email": email, "name": "Net", "password": "password123",
                                                     "role": "operations_admin"}, headers=admin["headers"])
    assert r.status_code == 201, r.text
    token = (await client.post("/api/admin/auth/login", json={"email": email, "password": "password123"})).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert (await client.post("/api/admin/auth/danger-code", json={"code": "482913", "password": "password123"},
                              headers=h)).status_code == 200
    body = {"action": "country.set_status", "payload": {"country": "BW", "status": "pilot"},
            "reason": "Open Botswana for the pilot"}
    r = await client.post("/api/admin/approvals", json=body, headers=h)
    assert r.status_code == 428 and r.json()["code"] == "danger_code_required"
    ok = {**h, "X-Danger-Code": "482913", "X-Danger-Reason": "Open Botswana for the pilot"}
    r = await client.post("/api/admin/approvals", json=body, headers=ok)
    assert r.status_code == 201, r.text
