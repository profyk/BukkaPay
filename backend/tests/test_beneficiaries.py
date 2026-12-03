"""Send money to a mobile number, saved beneficiaries, and profile edits."""
import pytest
from httpx import AsyncClient

from tests.conftest import TEST_PIN, unique_email, unique_phone, unique_username, verify_phone

pytestmark = pytest.mark.asyncio


def _local(e164: str) -> str:
    """+27821234567 -> 082 123 4567 (how people type a South African number)."""
    return "0" + e164[3:5] + " " + e164[5:8] + " " + e164[8:]


async def test_lookup_by_phone_international_and_local(client: AsyncClient, user: dict, other_user: dict):
    phone = other_user["user"]["phone"]
    # Not found until its owner proves the number with the texted code.
    r = await client.get(f"/api/wallet/lookup/{phone}", headers=user["headers"])
    assert r.status_code == 404
    await verify_phone(client, other_user)
    for typed in (phone, _local(phone), "00" + phone[1:]):
        r = await client.get(f"/api/wallet/lookup/{typed}", headers=user["headers"])
        assert r.status_code == 200, (typed, r.text)
        assert r.json()["walletId"] == other_user["user"]["walletId"]


async def test_lookup_unknown_phone_says_mobile_number(client: AsyncClient, user: dict):
    r = await client.get(f"/api/wallet/lookup/{unique_phone('ZA')}", headers=user["headers"])
    assert r.status_code == 404
    assert "mobile number" in r.json()["error"]


async def test_lookup_by_at_username(client: AsyncClient, user: dict, other_user: dict):
    r = await client.get(f"/api/wallet/lookup/@{other_user['user']['username']}", headers=user["headers"])
    assert r.status_code == 200
    assert r.json()["walletId"] == other_user["user"]["walletId"]


async def test_numeric_username_cannot_capture_a_phone_send(client: AsyncClient, user: dict):
    target = unique_phone("ZA")
    r = await client.post("/api/auth/signup", json={
        "name": "Squatter", "email": unique_email(), "username": target[1:], "password": "password123",
        "phone": unique_phone("ZA"), "residenceCountry": "ZA", "acceptTerms": True})
    assert r.status_code == 201, r.text
    r = await client.get(f"/api/wallet/lookup/{target}", headers=user["headers"])
    assert r.status_code == 404  # a number only ever matches a number


async def test_send_money_to_phone_number(client: AsyncClient, funded_user: dict, other_user: dict):
    await verify_phone(client, other_user)
    r = await client.post("/api/transfer", json={
        "pin": TEST_PIN, "fromCardId": funded_user["card_id"], "toUserId": _local(other_user["user"]["phone"]),
        "amount": "25.00"}, headers=funded_user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["recipient"]["walletId"] == other_user["user"]["walletId"]


async def test_beneficiaries_add_list_update_remove(client: AsyncClient, funded_user: dict, other_user: dict):
    h = funded_user["headers"]
    await verify_phone(client, other_user)
    r = await client.post("/api/beneficiaries", json={"identifier": other_user["user"]["phone"], "nickname": "Sis"},
                          headers=h)
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["walletId"] == other_user["user"]["walletId"] and b["nickname"] == "Sis" and b["name"] == "Other User"
    assert "•••" in b["maskedPhone"] and other_user["user"]["phone"] not in str(b)

    # Adding the same person again (by username) returns the saved one, not a duplicate.
    r = await client.post("/api/beneficiaries", json={"identifier": "@" + other_user["user"]["username"]}, headers=h)
    assert r.status_code == 200 and r.json()["id"] == b["id"]

    r = await client.patch(f"/api/beneficiaries/{b['id']}", json={"isFavorite": True, "nickname": "Big sis"}, headers=h)
    assert r.status_code == 200 and r.json()["isFavorite"] and r.json()["nickname"] == "Big sis"

    # Paying them records when; the list shows it.
    r = await client.post("/api/transfer", json={"pin": TEST_PIN, "fromCardId": funded_user["card_id"],
                                                 "toUserId": b["walletId"], "amount": "10.00"}, headers=h)
    assert r.status_code == 200, r.text
    r = await client.get("/api/beneficiaries", headers=h)
    listed = r.json()
    assert len(listed) == 1 and listed[0]["lastPaidAt"]

    # Another customer can't see or remove them.
    r = await client.delete(f"/api/beneficiaries/{b['id']}", headers=other_user["headers"])
    assert r.status_code == 404
    r = await client.delete(f"/api/beneficiaries/{b['id']}", headers=h)
    assert r.status_code == 200
    assert (await client.get("/api/beneficiaries", headers=h)).json() == []


async def test_beneficiary_must_be_a_real_user_and_not_yourself(client: AsyncClient, user: dict):
    r = await client.post("/api/beneficiaries", json={"identifier": "BKP-NOPE"}, headers=user["headers"])
    assert r.status_code == 404
    r = await client.post("/api/beneficiaries", json={"identifier": user["user"]["walletId"]}, headers=user["headers"])
    assert r.status_code == 400


async def test_legacy_contact_shows_as_beneficiary(client: AsyncClient, user: dict, other_user: dict):
    r = await client.post("/api/contacts", json={"name": "Old contact", "username": other_user["user"]["username"],
                                                 "color": "#000000"}, headers=user["headers"])
    assert r.status_code == 201
    r = await client.post("/api/contacts", json={"name": "Nobody", "username": "no-such-user-xyz",
                                                 "color": "#000000"}, headers=user["headers"])
    listed = (await client.get("/api/beneficiaries", headers=user["headers"])).json()
    assert [b["walletId"] for b in listed] == [other_user["user"]["walletId"]]


async def test_profile_name_edit(client: AsyncClient, user: dict):
    r = await client.patch("/api/auth/profile", json={"name": "  Ama   Kwarteng "}, headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Ama Kwarteng"
    assert r.json()["accountType"] == "personal"  # the app keeps the full user after saving
    assert (await client.get("/api/auth/me", headers=user["headers"])).json()["name"] == "Ama Kwarteng"
    r = await client.patch("/api/auth/profile", json={"name": "A"}, headers=user["headers"])
    assert r.status_code == 400


async def test_profile_cannot_change_phone_without_a_code(client: AsyncClient, user: dict):
    r = await client.patch("/api/auth/profile", json={"phone": unique_phone("ZA")}, headers=user["headers"])
    assert r.status_code == 409
    # Saving the same number (typed locally) is not a change.
    r = await client.patch("/api/auth/profile", json={"name": "Same Number", "phone": _local(user["user"]["phone"])},
                           headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == user["user"]["phone"]
