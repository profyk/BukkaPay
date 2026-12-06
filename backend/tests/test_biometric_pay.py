"""Confirm payments with Face ID / fingerprint (app.services.biometric_pay): a signed single-use challenge
stands in for the PIN on any payment; the PIN stays the master."""
from httpx import AsyncClient

from app.services.biometric_pay import sign
from tests.conftest import TEST_PIN


async def _enroll(client: AsyncClient, headers: dict, pin: str = TEST_PIN) -> dict:
    r = await client.post("/api/auth/biometric-pay/enroll", json={"pin": pin, "platform": "ios", "name": "iPhone"},
                          headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


async def _assertion(client: AsyncClient, headers: dict, key: dict, *, secret: str | None = None) -> str:
    r = await client.post("/api/auth/biometric-pay/challenge", json={"keyId": key["keyId"]}, headers=headers)
    assert r.status_code == 200, r.text
    ch = r.json()["challenge"]
    return f"bio1.{key['keyId']}.{ch}.{sign(secret or key['secret'], ch)}"


async def _transfer(client: AsyncClient, sender: dict, to: dict, pin: str):
    return await client.post("/api/transfer", json={
        "pin": pin, "fromCardId": sender["card_id"], "toUserId": to["user"]["walletId"], "amount": "10.00",
    }, headers=sender["headers"])


async def test_biometric_confirmation_pays_once(client: AsyncClient, funded_user: dict, other_user: dict):
    key = await _enroll(client, funded_user["headers"])
    assertion = await _assertion(client, funded_user["headers"], key)
    r = await _transfer(client, funded_user, other_user, assertion)
    assert r.status_code in (200, 201), r.text
    # The same confirmation can't pay twice (single-use challenge).
    r = await _transfer(client, funded_user, other_user, assertion)
    assert r.status_code == 401, r.text
    keys = (await client.get("/api/auth/biometric-pay/keys", headers=funded_user["headers"])).json()
    assert [k["id"] for k in keys] == [key["keyId"]] and keys[0]["lastUsedAt"]


async def test_wrong_signature_counts_as_wrong_pin(client: AsyncClient, funded_user: dict, other_user: dict):
    key = await _enroll(client, funded_user["headers"])
    bad = await _assertion(client, funded_user["headers"], key, secret="not-the-key")
    r = await _transfer(client, funded_user, other_user, bad)
    assert r.status_code == 401 and "4 attempt(s) remaining" in r.json()["error"], r.text


async def test_enroll_needs_the_real_pin_and_a_phone(client: AsyncClient, user: dict):
    r = await client.post("/api/auth/biometric-pay/enroll", json={"pin": "0000", "platform": "ios"},
                          headers=user["headers"])
    assert r.status_code == 401
    r = await client.post("/api/auth/biometric-pay/enroll", json={"pin": TEST_PIN, "platform": "web"},
                          headers=user["headers"])
    assert r.status_code == 400
    # A biometric confirmation can't be used to turn biometrics on (the PIN must be typed).
    key = await _enroll(client, user["headers"])
    assertion = await _assertion(client, user["headers"], key)
    r = await client.post("/api/auth/biometric-pay/enroll", json={"pin": assertion, "platform": "ios"},
                          headers=user["headers"])
    assert r.status_code == 400


async def test_another_users_challenge_or_key_is_refused(client: AsyncClient, funded_user: dict, other_user: dict):
    mine = await _enroll(client, funded_user["headers"])
    theirs = await _enroll(client, other_user["headers"])
    r = await client.post("/api/auth/biometric-pay/challenge", json={"keyId": theirs["keyId"]},
                          headers=funded_user["headers"])
    assert r.status_code == 404
    # A challenge issued to the other user, signed with their key, doesn't pay from my account.
    stolen = await _assertion(client, other_user["headers"], theirs)
    r = await _transfer(client, funded_user, other_user, stolen)
    assert r.status_code == 401
    # Nor does their challenge relabelled with my key id.
    ch = stolen.split(".")[2]
    r = await _transfer(client, funded_user, other_user, f"bio1.{mine['keyId']}.{ch}.{sign(mine['secret'], ch)}")
    assert r.status_code == 401


async def test_pin_change_and_turning_off_revoke_keys(client: AsyncClient, funded_user: dict, other_user: dict):
    key = await _enroll(client, funded_user["headers"])
    r = await client.delete(f"/api/auth/biometric-pay/keys/{key['keyId']}", headers=funded_user["headers"])
    assert r.status_code == 200
    r = await client.post("/api/auth/biometric-pay/challenge", json={"keyId": key["keyId"]},
                          headers=funded_user["headers"])
    assert r.status_code == 404

    key = await _enroll(client, funded_user["headers"])
    assertion = await _assertion(client, funded_user["headers"], key)
    r = await client.post("/api/auth/pin", json={"newPin": "5937", "currentPin": TEST_PIN},
                          headers=funded_user["headers"])
    assert r.status_code == 200, r.text
    r = await _transfer(client, funded_user, other_user, assertion)
    assert r.status_code == 401  # the key went with the old PIN
    assert (await client.get("/api/auth/biometric-pay/keys", headers=funded_user["headers"])).json() == []
