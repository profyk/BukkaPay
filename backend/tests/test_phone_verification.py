"""Mobile number verification: a 6-digit code texted by BulkSMS (faked in conftest), typed back in the app."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.core.redis import get_redis
from app.db.base import get_session_factory
from app.models.user import User
from tests.conftest import (
    SENT_SMS,
    TEST_PIN,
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


async def test_change_number_needs_pin_and_tells_the_old_number(client: AsyncClient, user: dict):
    await verify_phone(client, user)
    old = user["user"]["phone"]
    new = unique_phone("ZA")
    await _no_wait(user)

    r = await client.post("/api/auth/phone/send-code", json={"phone": new}, headers=user["headers"])
    assert r.status_code == 400 and "PIN" in r.json()["error"]
    r = await client.post("/api/auth/phone/send-code", json={"phone": new, "pin": "0000"}, headers=user["headers"])
    assert r.status_code == 401
    r = await client.post("/api/auth/phone/send-code", json={"phone": new, "pin": TEST_PIN}, headers=user["headers"])
    assert r.status_code == 200, r.text
    assert SENT_SMS[-1][0] == new

    # Until the new code is typed, the old number stays.
    assert (await client.get("/api/auth/me", headers=user["headers"])).json()["phone"] == old
    r = await client.post("/api/auth/phone/verify", json={"code": last_sms_code(new)}, headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == new and r.json()["phoneVerified"] is True
    assert SENT_SMS[-1][0] == old and "changed" in SENT_SMS[-1][1]


async def test_a_verified_number_belongs_to_one_account(client: AsyncClient, user: dict, other_user: dict):
    await verify_phone(client, other_user)
    taken = other_user["user"]["phone"]

    r = await client.post("/api/auth/phone/send-code", json={"phone": taken}, headers=user["headers"])
    assert r.status_code == 400 and "another BukkaPay account" in r.json()["error"]

    # Nobody can sign up with it either.
    r = await client.post("/api/auth/signup", json={
        "name": "Copycat", "email": unique_email(), "username": unique_username(), "password": "password123",
        "phone": taken, "residenceCountry": "ZA", "acceptTerms": True})
    assert r.status_code == 400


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


async def test_account_without_a_number_adds_one_by_code(client: AsyncClient, user: dict):
    async with get_session_factory()() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(user["user"]["id"])).values(phone=None))
        await db.commit()
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 400 and "Add your mobile number" in r.json()["error"]
    new = unique_phone("ZA")
    local = "0" + new[3:]
    r = await client.post("/api/auth/phone/send-code", json={"phone": local}, headers=user["headers"])
    assert r.status_code == 200, r.text  # no PIN: there was no verified number to protect
    r = await client.post("/api/auth/phone/verify", json={"code": last_sms_code(new)}, headers=user["headers"])
    assert r.status_code == 200 and r.json()["phone"] == new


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
