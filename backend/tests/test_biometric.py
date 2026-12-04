"""Biometric sign-in with a device credential: enrol (password), sign in (rotating secret, previous one valid until
the new one is used), revoke, brute-force lockout, password reset revokes all, no password stored on the phone."""
import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


async def _enroll(client, user, **over):
    import uuid as _u

    from sqlalchemy import update

    from app.db.base import get_session_factory
    from app.models.user import User

    async with get_session_factory()() as db:  # biometric sign-in is for confirmed accounts
        await db.execute(update(User).where(User.id == _u.UUID(user["user"]["id"])).values(verified=True))
        await db.commit()
    body = {"name": "Pixel 9", "platform": "android", "password": "password123", **over}
    return await client.post("/api/auth/biometric/enroll", json=body, headers=user["headers"])


async def _login(client, device_id, secret):
    return await client.post("/api/auth/biometric/login", json={"deviceId": device_id, "secret": secret})


async def test_enrol_and_sign_in_with_rotation(client: AsyncClient, user: dict):
    assert (await _enroll(client, user, password="wrong")).status_code == 403
    assert (await _enroll(client, user, platform="web")).status_code == 400
    r = await _enroll(client, user)
    assert r.status_code == 201, r.text
    dev, s1 = r.json()["deviceId"], r.json()["secret"]

    r = await _login(client, dev, s1)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"] and body["user"]["email"] == user["user"]["email"]
    s2 = body["deviceSecret"]
    assert s2 != s1
    # The phone lost that answer: the previous secret still works once more…
    r = await _login(client, dev, s1)
    assert r.status_code == 200
    s3 = r.json()["deviceSecret"]
    # …and once the newest secret is used, older ones stop.
    assert (await _login(client, dev, s3)).status_code == 200
    assert (await _login(client, dev, s1)).status_code == 401

    devices = (await client.get("/api/auth/biometric/devices", headers=user["headers"])).json()
    assert devices[0]["name"] == "Pixel 9" and devices[0]["lastUsedAt"]


async def test_wrong_secrets_revoke_the_device(client: AsyncClient, user: dict):
    r = await _enroll(client, user)
    dev, secret = r.json()["deviceId"], r.json()["secret"]
    for _ in range(5):
        assert (await _login(client, dev, "guess")).status_code == 401
    assert (await _login(client, dev, secret)).status_code == 401  # revoked after 5 wrong tries


async def test_customer_removes_a_device_and_password_reset_revokes_all(client: AsyncClient, user: dict):
    r = await _enroll(client, user)
    dev, secret = r.json()["deviceId"], r.json()["secret"]
    assert (await client.delete(f"/api/auth/biometric/devices/{dev}", headers=user["headers"])).status_code == 200
    assert (await _login(client, dev, secret)).status_code == 401

    r = await _enroll(client, user)
    dev2, secret2 = r.json()["deviceId"], r.json()["secret"]
    # A password reset (through the real API) signs every phone out of biometric sign-in.
    from app.core.redis import get_redis

    await get_redis().set("pwreset:test-token-123", user["user"]["id"], ex=600)
    r = await client.post("/api/auth/reset-password", json={"token": "test-token-123", "password": "newpassword456"})
    assert r.status_code == 200, r.text
    assert (await _login(client, dev2, secret2)).status_code == 401


async def test_unknown_device(client: AsyncClient):
    assert (await _login(client, "not-a-uuid", "x")).status_code == 401
