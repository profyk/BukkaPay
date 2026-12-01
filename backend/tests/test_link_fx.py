"""Multi-currency payment links: priced in the payer's currency, paid out in USD (IB) or local (LB)."""

from decimal import Decimal

from httpx import AsyncClient

from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup
from tests.test_trade import _rate
from tests.test_yellowcard import _no_market_mids, _wallets


async def _link(client: AsyncClient, u: dict, **body) -> dict:
    r = await client.post("/api/payment-links", json={"amount": "100.00", "description": "Design work", **body},
                          headers=u["headers"])
    assert r.status_code == 201, r.text
    return r.json()


async def _pay_by_card(client: AsyncClient, link_id: str, amount: str | None = None) -> dict:
    r = await client.post(f"/api/payment-links/{link_id}/checkout", json={"amount": amount, "payerName": "Jane (UK)",
                                                                          "payerEmail": "jane@example.co.uk"})
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    r = await client.post(f"/api/dev/payment-links/checkout/{ref}/simulate")
    assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    again = await client.post(f"/api/dev/payment-links/checkout/{ref}/simulate")
    assert again.json()["status"] == "completed"  # a checkout settles once
    return r.json()


async def test_uk_payer_pays_gbp_creator_gets_usd(client: AsyncClient):
    await _no_market_mids()
    await _rate("GBP", "USD", "1.270000", "0")
    u = await signup(client, kyc_level=2)
    w = await _wallets(client, u)
    q = (await client.post("/api/payment-links/fx-quote", json={"payerCountry": "GB", "receiveIn": "usd",
                                                                 "amount": "100.00"}, headers=u["headers"])).json()
    assert q["payerCurrency"] == "GBP" and q["receiveCurrency"] == "USD" and q["cardCheckout"] is True
    assert Decimal(q["conversionFee"]) == Decimal("2.54")  # 2% of $127.00

    link = await _link(client, u, payerCountry="GB", receiveIn="usd")
    assert link["currency"] == "GBP" and link["receiveCurrency"] == "USD" and link["cardCheckout"] is True
    public = (await client.get(f"/api/payment-links/{link['id']}")).json()
    assert public["currency"] == "GBP" and public["amount"] == "100.00"

    before = await card_balance(w["core_usd"]["id"])
    await _pay_by_card(client, link["id"])
    received = await card_balance(w["core_usd"]["id"]) - before
    assert received == Decimal(q["estimatedReceive"]) and received > 0
    assert (await client.get(f"/api/payment-links/{link['id']}")).json()["status"] == "paid"
    await assert_ledger_consistent()


async def test_us_payer_pays_usd_creator_gets_local_rand(client: AsyncClient):
    await _no_market_mids()
    await _rate("USD", "ZAR", "18.000000", "0")
    u = await signup(client, kyc_level=2)
    w = await _wallets(client, u)
    link = await _link(client, u, payerCountry="US", receiveIn="local")
    assert link["currency"] == "USD" and link["receiveCurrency"] == "ZAR"
    before = await card_balance(w["local_sub"]["id"])
    await _pay_by_card(client, link["id"])
    got = await card_balance(w["local_sub"]["id"]) - before
    assert Decimal("1700") < got <= Decimal("1764.00")  # $100 -> R1800 less 2% spread and any link fee
    await assert_ledger_consistent()


async def test_same_currency_and_bank_rules(client: AsyncClient):
    u = await signup(client, kyc_level=2)
    # A South African payer pays rand; the creator keeps rand: no conversion at all.
    link = await _link(client, u, payerCountry="ZA", receiveIn="local")
    assert link["currency"] == "ZAR" and link["receiveCurrency"] == "ZAR"
    r = await client.post("/api/payment-links", json={"amount": "50", "payerCountry": "GB", "destination": "bank",
                                                      "bankDetails": {"bankId": "fnb", "accountHolder": "X",
                                                                      "accountNumber": "62012345678"}},
                          headers=u["headers"])
    assert r.status_code == 400
    r = await client.post("/api/payment-links", json={"amount": "50", "payerCountry": "XX"}, headers=u["headers"])
    assert r.status_code == 400
