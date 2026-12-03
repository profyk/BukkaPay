"""Mobile number verification: a 6-digit code texted by BulkSMS (faked in conftest), typed back in the app."""

import pytest
from httpx import AsyncClient

from app.core.redis import get_redis
from tests.conftest import (
    SENT_SMS,
    last_sms_code,
    unique_email,
    unique_phone,
    unique_username,
    verify_phone,
)

pytestmark = pytest.mark.asyncio


async def _no_wait(account: dict) -> None:
    """Skip the 60-second resend wait between steps of a test."""
    await get_redis().delete(f"phoneotp-wait:{account['user']['id']}")


async def _signup(client: AsyncClient, phone: str) -> dict:
    r = await client.post("/api/auth/signup", json={
        "name": "Phone Person", "email": unique_email(), "username": unique_username(), "password": "password123",
        "phone": phone, "residenceCountry": "ZA", "acceptTerms": True})
    assert r.status_code == 201, r.text
    body = r.json()
    return {"user": body["user"], "headers": {"Authorization": f"Bearer {body['token']}"}}


async def test_new_number_starts_unverified_and_code_confirms_it(client: AsyncClient, user: dict):
    assert user["user"]["phoneVerified"] is False
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 200, r.text
    assert "•••" in r.json()["sentTo"] and user["user"]["phone"] not in r.text
    to, body = SENT_SMS[-1]
    assert to == user["user"]["phone"] and "BukkaPay" in body
    code = last_sms_code(to)
    # The code is never stored as typed.
    assert code not in (await get_redis().get(f"phoneotp:{user['user']['id']}"))

    wrong = "000000" if code != "000000" else "111111"
    r = await client.post("/api/auth/phone/verify", json={"code": wrong}, headers=user["headers"])
    assert r.status_code == 400 and "4 tries left" in r.json()["error"]

    r = await client.post("/api/auth/phone/verify", json={"code": code}, headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["phoneVerified"] is True
    assert (await client.get("/api/auth/me", headers=user["headers"])).json()["phoneVerified"] is True

    # Nothing left to verify; the used code is gone.
    await _no_wait(user)
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 400 and "already verified" in r.json()["error"]
    r = await client.post("/api/auth/phone/verify", json={"code": code}, headers=user["headers"])
    assert r.status_code == 400


async def test_resend_wait_and_five_wrong_codes_kill_the_code(client: AsyncClient, user: dict):
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])).status_code == 200
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 429 and "wait" in r.json()["error"]
    code = last_sms_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        r = await client.post("/api/auth/phone/verify", json={"code": wrong}, headers=user["headers"])
        assert r.status_code == 400
    assert "Ask for a new one" in r.json()["error"]
    r = await client.post("/api/auth/phone/verify", json={"code": code}, headers=user["headers"])
    assert r.status_code == 400  # even the right code is dead now


async def test_an_unproven_copy_does_not_lock_out_the_real_owner(client: AsyncClient):
    number = unique_phone("ZA")
    squatter = await _signup(client, number)
    owner = await _signup(client, number)  # allowed: the first one never proved the number
    await verify_phone(client, owner)

    r = await client.post("/api/auth/phone/send-code", json={}, headers=squatter["headers"])
    assert r.status_code == 400 and "another BukkaPay account" in r.json()["error"]

    # Sending to the number reaches the owner, never the squatter.
    r = await client.get(f"/api/wallet/lookup/{number}", headers=squatter["headers"])
    assert r.status_code == 200 and r.json()["walletId"] == owner["user"]["walletId"]


async def test_two_accounts_racing_for_one_number_first_code_wins(client: AsyncClient):
    number = unique_phone("ZA")
    a = await _signup(client, number)
    b = await _signup(client, number)
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=a["headers"])).status_code == 200
    code_a = last_sms_code(number)
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=b["headers"])).status_code == 200
    code_b = last_sms_code(number)
    r = await client.post("/api/auth/phone/verify", json={"code": code_b}, headers=b["headers"])
    assert r.status_code == 200, r.text
    r = await client.post("/api/auth/phone/verify", json={"code": code_a}, headers=a["headers"])
    assert r.status_code == 400 and "another BukkaPay account" in r.json()["error"]


async def test_production_without_bulksms_says_so(client: AsyncClient, user: dict, monkeypatch):
    from app.integrations import bulksms
    from app.services import phone_verification

    class _Prod:
        is_production = True
        secret_key = "x"

    monkeypatch.setattr(bulksms, "is_configured", lambda: False)
    monkeypatch.setattr(phone_verification, "get_settings", lambda: _Prod())
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 503


async def test_failed_sms_is_a_503_and_no_code_is_kept(client: AsyncClient, user: dict, monkeypatch):
    from app.integrations import bulksms

    async def _down(*a, **k):
        raise bulksms.SmsUnavailable("refused")

    monkeypatch.setattr(bulksms, "send_sms", _down)
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 503
    assert await get_redis().get(f"phoneotp:{user['user']['id']}") is None


async def test_send_code_only_confirms_the_number_on_the_account(client: AsyncClient, user: dict):
    # A different number can't be slipped in here: that's a contact change (two codes).
    r = await client.post("/api/auth/phone/send-code", json={"phone": unique_phone("ZA")}, headers=user["headers"])
    assert r.status_code == 200
    assert SENT_SMS[-1][0] == user["user"]["phone"]
