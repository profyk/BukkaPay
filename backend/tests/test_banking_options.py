"""Each country uses its own banks: options come from the customer's country, and
Stitch (South Africa) refuses customers elsewhere."""

from httpx import AsyncClient

from tests.conftest import unique_email, unique_username


async def _customer(client: AsyncClient, country: str) -> dict:
    r = await client.post("/api/auth/signup", json={
        "name": "Bank Test", "email": unique_email(), "username": unique_username(), "password": "password123",
        "residenceCountry": country, "acceptTerms": True})
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    return {"headers": {"Authorization": f"Bearer {token}"}}


async def test_south_africa_gets_stitch(client: AsyncClient):
    za = await _customer(client, "ZA")
    r = await client.get("/api/wallet/banking-options", headers=za["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["country"] == "ZA" and body["currency"] == "ZAR"
    stitch_in = [o for o in body["topUp"] if o["provider"] == "stitch"]
    stitch_out = [o for o in body["withdraw"] if o["provider"] == "stitch"]
    assert stitch_in and stitch_out
    assert stitch_in[0]["method"] == "bank" and stitch_in[0]["route"] == "/api/wallet/topup/stitch"


async def test_other_countries_never_get_south_african_banks(client: AsyncClient):
    r = await client.get("/api/public/countries")
    others = [c["code"] for c in r.json() if c["code"] != "ZA" and c.get("status") in ("pilot", "live")]
    if not others:
        return
    bw = await _customer(client, others[0])
    body = (await client.get("/api/wallet/banking-options", headers=bw["headers"])).json()
    assert body["country"] == others[0]
    assert not any(o["provider"] == "stitch" for o in body["topUp"] + body["withdraw"])
    assert all(o["status"] != "available" or o["route"] for o in body["topUp"] + body["withdraw"])


async def test_botswana_options_are_its_own_providers(client: AsyncClient):
    from app.db.base import get_session_factory
    from app.network import banking

    async with get_session_factory()() as db:
        bw = await banking.options(db, "BW")
        za = await banking.options(db, "ZA")
    assert bw["country"] == "BW"
    providers = {o["provider"] for o in bw["topUp"] + bw["withdraw"]}
    assert "stitch" not in providers
    assert providers, "Botswana should list its contracted/planned providers (coming soon)"
    assert all(o["status"] == "coming_soon" and o["route"] is None for o in bw["topUp"] + bw["withdraw"])
    assert any(o["provider"] == "stitch" and o["status"] == "available" for o in za["topUp"])


async def test_stitch_refuses_customers_outside_south_africa(client: AsyncClient):
    from app.core.errors import ApiError
    from app.db.base import get_session_factory
    from app.network import banking

    async with get_session_factory()() as db:
        await banking.require_live(db, provider="stitch", country="ZA", capability="collect_bank", currency="ZAR")
        for country in ("BW", "NG", None):
            try:
                await banking.require_live(db, provider="stitch", country=country, capability="collect_bank",
                                           currency="ZAR")
            except ApiError as e:
                assert e.status_code == 403
            else:
                raise AssertionError(f"Stitch accepted a customer in {country}")
