"""Speed guard: the endpoints every app screen calls stay within a small, fixed number of database queries, no matter
how many items the customer has (no N+1). Fails if a change makes them slower."""
import uuid

from httpx import AsyncClient
from sqlalchemy import event

from app.db.base import get_engine
from tests.conftest import TEST_PIN, fund_card
from tests.test_network import signup


class Counter:
    def __init__(self):
        self.n = 0

    def __call__(self, *a, **k):
        self.n += 1


async def _count(client: AsyncClient, path: str, headers: dict) -> int:
    c = Counter()
    event.listen(get_engine().sync_engine, "before_cursor_execute", c)
    try:
        r = await client.get(path, headers=headers)
        assert r.status_code == 200, (path, r.text[:200])
    finally:
        event.remove(get_engine().sync_engine, "before_cursor_execute", c)
    return c.n


async def test_home_screen_endpoints_have_no_n_plus_one(client: AsyncClient):
    me, friend = await signup(client), await signup(client)
    await fund_card(me["card_id"], "500.00")

    async def send(n):
        for _ in range(n):
            await client.post("/api/transfer", json={"fromCardId": me["card_id"], "toUserId": friend["user"]["walletId"],
                                                     "amount": "10.00", "pin": TEST_PIN},
                              headers={**me["headers"], "Idempotency-Key": uuid.uuid4().hex})

    paths = ["/api/cards", "/api/transactions", "/api/notifications", "/api/features/explore", "/api/autopays",
             "/api/auth/me"]
    await send(2)
    few = {p: await _count(client, p, me["headers"]) for p in paths}
    await send(8)
    many = {p: await _count(client, p, me["headers"]) for p in paths}
    print("\nqueries per request:", few)
    for p in paths:
        assert many[p] <= few[p] + 1, f"{p}: {few[p]} queries with 2 payments, {many[p]} with 10 — an N+1 crept in"
        assert many[p] <= 25, f"{p} makes {many[p]} queries"
