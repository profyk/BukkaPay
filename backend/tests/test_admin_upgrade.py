"""Admin: wallets (filters, overview, activity), users (filters, IB/LB detail),
revenue models / overview and the pricing catalogue."""

from decimal import Decimal

from httpx import AsyncClient

from tests.conftest import fund_card
from tests.test_network import signup


async def test_wallets_filters_overview_and_activity(client: AsyncClient, admin: dict):
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "75.00")
    h = admin["headers"]
    r = await client.get("/api/admin/wallets", params={"search": u["user"]["email"]}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pagination"]["total"] == len(body["wallets"]) >= 2  # IB + LB, total honours the filter
    lb = next(w for w in body["wallets"] if w["walletType"] == "local_sub")
    assert lb["balance"] == "75.00" and lb["held"] == "0.00" and lb["currency"] == "ZAR"

    r = await client.get("/api/admin/wallets", params={"walletType": "core_usd", "status": "funded",
                                                       "sort": "balance_desc"}, headers=h)
    assert r.status_code == 200 and all(w["walletType"] == "core_usd" for w in r.json()["wallets"])

    ov = (await client.get("/api/admin/wallets/overview", headers=h)).json()
    assert any(o["walletType"] == "local_sub" and o["currency"] == "ZAR" for o in ov)

    act = (await client.get(f"/api/admin/wallets/{lb['id']}/activity", headers=h)).json()
    assert act["ledgerAccount"]["balance"] == "75.00"
    assert act["postings"] and all(p["sealed"] for p in act["postings"])


async def test_users_filters_and_wallet_detail(client: AsyncClient, admin: dict):
    u = await signup(client, kyc_level=2)
    h = admin["headers"]
    r = await client.get("/api/admin/users", params={"q": u["user"]["email"], "kyc": "verified",
                                                     "accountType": "personal", "country": "ZA"}, headers=h)
    assert r.status_code == 200, r.text
    rows = r.json()["users"]
    assert len(rows) == 1 and rows[0]["kycLevel"] == 2 and rows[0]["accountType"] == "personal"
    assert rows[0]["residenceCountry"] == "ZA"
    assert (await client.get("/api/admin/users", params={"q": u["user"]["email"], "kyc": "unverified"},
                             headers=h)).json()["users"] == []
    d = (await client.get(f"/api/admin/users/{u['user']['id']}", headers=h)).json()
    assert {w["walletType"] for w in d["wallets"]} >= {"core_usd", "local_sub"}
    assert "issuedCards" in d


async def test_revenue_overview_and_pricing_catalogue(client: AsyncClient, admin: dict):
    h = admin["headers"]
    r = await client.get("/api/admin/revenue/overview", params={"days": 30}, headers=h)
    assert r.status_code == 200, r.text
    o = r.json()
    families = {m["family"] for m in o["models"]}
    assert {"fx", "fees", "subscriptions", "merchant_fees"} <= families
    assert next(m for m in o["models"] if m["family"] == "subscriptions")["payer"] == "Merchants only"
    for c in o["currencies"]:
        assert Decimal(c["net"]) == Decimal(c["revenue"]) - Decimal(c["costs"])

    cat = (await client.get("/api/admin/pricing/catalogue", headers=h)).json()
    products = {p["product"]: p for p in cat}
    assert products["move_lb_to_ib"]["creatable"] is True
    assert "account_monthly" not in products or products["account_monthly"]["creatable"] is False

    # Admins can now price the LB <-> IB move; customer monthly plans can't be created any more.
    r = await client.post("/api/admin/network/fees", json={"product": "move_lb_to_ib", "countryCode": "ZA",
                                                           "currency": "ZAR", "percentage": "1.5", "fixed": "0"},
                          headers=h)
    assert r.status_code == 201, r.text
    await client.post(f"/api/admin/network/fees/{r.json()['id']}/retire", headers=h)
    r = await client.post("/api/admin/network/fees", json={"product": "account_monthly", "currency": "ZAR",
                                                           "fixed": "25"}, headers=h)
    assert r.status_code == 400
