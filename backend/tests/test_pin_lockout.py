"""A wrong PIN ends the request with an error (the DB rolls back); the count and the lockout must still stick."""
import pytest
from httpx import AsyncClient

from tests.conftest import TEST_PIN

pytestmark = pytest.mark.asyncio


async def _send(client, u, other, pin):
    return await client.post("/api/transfer", json={"pin": pin, "fromCardId": u["card_id"],
                             "toUserId": other["user"]["walletId"], "amount": "10.00"}, headers=u["headers"])


async def test_five_wrong_pins_lock_payments(client: AsyncClient, funded_user: dict, other_user: dict):
    left = []
    for _ in range(4):
        r = await _send(client, funded_user, other_user, "0000")
        assert r.status_code == 401
        left.append(r.json()["error"])
    assert left == [f"Incorrect PIN. {n} attempt(s) remaining." for n in (4, 3, 2, 1)]
    assert (await _send(client, funded_user, other_user, "0000")).status_code == 423
    # Locked: even the right PIN is refused, and the status says so.
    assert (await _send(client, funded_user, other_user, TEST_PIN)).status_code == 423
    assert (await client.get("/api/auth/pin/status", headers=funded_user["headers"])).json()["locked"] is True


async def test_right_pin_resets_the_count(client: AsyncClient, funded_user: dict, other_user: dict):
    for _ in range(3):
        assert (await _send(client, funded_user, other_user, "0000")).status_code == 401
    r = await _send(client, funded_user, other_user, TEST_PIN)
    assert r.status_code == 200, r.text
    r = await _send(client, funded_user, other_user, "0000")
    assert r.json()["error"] == "Incorrect PIN. 4 attempt(s) remaining."


async def test_changing_pin_is_limited_too(client: AsyncClient, user: dict):
    for _ in range(4):
        r = await client.post("/api/auth/pin", json={"newPin": "1357", "currentPin": "0000"}, headers=user["headers"])
        assert r.status_code == 401
    r = await client.post("/api/auth/pin", json={"newPin": "1357", "currentPin": "0000"}, headers=user["headers"])
    assert r.status_code == 423
