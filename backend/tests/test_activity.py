"""Customer activity (home screen, Activity tab, transaction slip): money in / out filters, paging, per-wallet and
search filters, each row's currency and direction, and one transaction readable only by its owner."""
import uuid

from httpx import AsyncClient

from tests.conftest import TEST_PIN, fund_card
from tests.test_network import signup


async def _send(client, sender, recipient, amount):
    r = await client.post("/api/transfer", json={"fromCardId": sender["card_id"], "toUserId": recipient["user"]["walletId"],
                                                 "amount": amount, "pin": TEST_PIN},
                          headers={**sender["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code in (200, 201), r.text


async def test_activity_filters_paging_currency_and_ownership(client: AsyncClient):
    me, friend = await signup(client), await signup(client)
    await fund_card(me["card_id"], "500.00")
    await fund_card(friend["card_id"], "500.00")
    for amount in ("10.00", "20.00", "30.00"):
        await _send(client, me, friend, amount)
    await _send(client, friend, me, "15.00")

    rows = (await client.get("/api/transactions", headers=me["headers"])).json()
    assert all(r["currency"] == me["currency"] for r in rows if r["cardId"] == me["card_id"])
    assert {r["direction"] for r in rows} <= {"in", "out"}
    ins = (await client.get("/api/transactions", params={"direction": "in"}, headers=me["headers"])).json()
    outs = (await client.get("/api/transactions", params={"direction": "out"}, headers=me["headers"])).json()
    assert ins and all(r["direction"] == "in" for r in ins)
    assert len(outs) >= 3 and all(r["direction"] == "out" for r in outs)

    page1 = (await client.get("/api/transactions", params={"limit": 2}, headers=me["headers"])).json()
    page2 = (await client.get("/api/transactions", params={"limit": 2, "offset": 2}, headers=me["headers"])).json()
    assert len(page1) == 2 and page2 and not {r["id"] for r in page1} & {r["id"] for r in page2}
    mine = (await client.get("/api/transactions", params={"cardId": me["card_id"]}, headers=me["headers"])).json()
    assert mine and all(r["cardId"] == me["card_id"] for r in mine)
    word = rows[0]["title"].split()[0]
    found = (await client.get("/api/transactions", params={"q": word}, headers=me["headers"])).json()
    assert found and all(word.lower() in (r["title"] + r["category"]).lower() for r in found)
    assert (await client.get("/api/transactions", params={"cardId": "nope"}, headers=me["headers"])).status_code == 404
    assert (await client.get("/api/transactions", params={"direction": "sideways"},
                             headers=me["headers"])).status_code in (400, 422)

    one = rows[0]
    r = await client.get(f"/api/transactions/{one['id']}", headers=me["headers"])
    assert r.status_code == 200 and r.json()["id"] == one["id"] and r.json()["currency"]
    assert (await client.get(f"/api/transactions/{one['id']}", headers=friend["headers"])).status_code == 404
    assert (await client.get("/api/transactions/not-an-id", headers=me["headers"])).status_code == 404
