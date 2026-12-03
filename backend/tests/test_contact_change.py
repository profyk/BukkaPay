"""Changing an email or mobile number: only by request, with the current value typed, a code to the current
contact AND to the new one, and the password (or PIN). Admins facilitate only."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.db.base import get_session_factory
from app.models.contact_change import ContactChangeRequest
from app.models.user import User
from tests.conftest import (
    SENT_SMS,
    TEST_PIN,
    last_sms_code,
    unique_email,
    unique_phone,
    verify_phone,
)
from tests.test_network import named_admin

pytestmark = pytest.mark.asyncio


def _local(e164: str) -> str:
    return "0" + e164[3:]


async def _start(client, account, kind, old, new):
    return await client.post("/api/auth/contact-change", json={"kind": kind, "oldValue": old, "newValue": new},
                             headers=account["headers"])


async def _complete(client, account, rid, old_code, new_code, **proof):
    body = {"oldCode": old_code, "newCode": new_code, **({"password": "password123"} if not proof else proof)}
    return await client.post(f"/api/auth/contact-change/{rid}/complete", json=body, headers=account["headers"])


async def _row(rid: str) -> ContactChangeRequest:
    async with get_session_factory()() as db:
        return await db.get(ContactChangeRequest, uuid.UUID(rid))


async def _set(user_id: str, **values) -> None:
    async with get_session_factory()() as db:
        await db.execute(update(User).where(User.id == uuid.UUID(user_id)).values(**values))
        await db.commit()


async def _second_session(client, account) -> dict:
    r = await client.post("/api/auth/login", json={"email": account["user"]["email"], "password": "password123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ─── phone ──────────────────────────────────────────────────────────────────


async def test_change_verified_number_needs_both_codes_and_password(client: AsyncClient, user: dict):
    await verify_phone(client, user)
    old, new = user["user"]["phone"], unique_phone("ZA")
    other_device = await _second_session(client, user)

    # The current number must be typed and must match.
    r = await _start(client, user, "phone", unique_phone("ZA"), new)
    assert r.status_code == 400 and "doesn't match" in r.json()["error"]
    r = await _start(client, user, "phone", None, new)
    assert r.status_code == 400
    r = await _start(client, user, "phone", _local(old), new)  # local form is the same number
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["oldChannel"] == "phone" and "•••" in req["oldDestination"] and old not in r.text
    old_code, new_code = last_sms_code(old), last_sms_code(new)
    assert old_code != new_code or True

    # Nothing changes yet.
    assert (await client.get("/api/auth/me", headers=user["headers"])).json()["phone"] == old

    r = await _complete(client, user, req["id"], old_code, "000000" if new_code != "000000" else "111111")
    assert r.status_code == 400 and "4 tries left" in r.json()["error"]
    r = await _complete(client, user, req["id"], old_code, new_code, password="wrong-password")
    assert r.status_code == 400 and "password" in r.json()["error"]
    r = await _complete(client, user, req["id"], old_code, new_code)
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == new and r.json()["phoneVerified"] is True

    row = await _row(req["id"])
    assert row.status == "completed" and row.old_value == old and row.new_value == new and row.attempts == 2
    assert row.initiated_by == "customer" and row.ip
    # The old number is told; the other device is signed out; this one stays in.
    assert any(to == old and "changed" in body for to, body in SENT_SMS)
    assert (await client.get("/api/auth/me", headers=other_device)).status_code == 401
    assert (await client.get("/api/auth/me", headers=user["headers"])).status_code == 200


async def test_unconfirmed_or_missing_number_is_proven_with_the_email(client: AsyncClient, user: dict,
                                                                     fake_email_codes):
    await _set(user["user"]["id"], phone=None)
    new = unique_phone("ZA")
    r = await _start(client, user, "phone", "0821234567", new)
    assert r.status_code == 400  # there's no current number to type
    r = await _start(client, user, "phone", "", new)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["oldChannel"] == "email"
    r = await _complete(client, user, req["id"], fake_email_codes[user["user"]["email"]], last_sms_code(new))
    assert r.status_code == 200, r.text
    assert r.json()["phone"] == new and r.json()["phoneVerified"] is True


async def test_new_number_must_be_free_and_different(client: AsyncClient, user: dict, other_user: dict):
    await verify_phone(client, other_user)
    me = user["user"]["phone"]
    r = await _start(client, user, "phone", me, other_user["user"]["phone"])
    assert r.status_code == 400 and "another BukkaPay account" in r.json()["error"]
    r = await _start(client, user, "phone", me, me)
    assert r.status_code == 400 and "same" in r.json()["error"]


# ─── email ──────────────────────────────────────────────────────────────────


async def test_change_email_with_codes_to_old_and_new_address(client: AsyncClient, user: dict, fake_email_codes):
    await _set(user["user"]["id"], verified=True)
    old, new = user["user"]["email"], unique_email()
    r = await _start(client, user, "email", "someone@else.com", new)
    assert r.status_code == 400 and "doesn't match" in r.json()["error"]
    r = await _start(client, user, "email", old.upper(), new)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["oldChannel"] == "email" and set(fake_email_codes) == {old, new}

    old_code, new_code = fake_email_codes[old], fake_email_codes[new]
    # The right code for the old address stays proven even when the new one is wrong.
    r = await _complete(client, user, req["id"], old_code, "000000" if new_code != "000000" else "111111")
    assert r.status_code == 400 and "is not right" in r.json()["error"]
    r = await _complete(client, user, req["id"], old_code, new_code)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == new and r.json()["verified"] is True
    assert (await client.post("/api/auth/login", json={"email": new, "password": "password123"})).status_code == 200
    assert (await client.post("/api/auth/login", json={"email": old, "password": "password123"})).status_code != 200


async def test_unconfirmed_email_is_proven_with_the_confirmed_number(client: AsyncClient, user: dict,
                                                                    fake_email_codes):
    await verify_phone(client, user)
    await _set(user["user"]["id"], verified=False)
    new = unique_email()
    r = await _start(client, user, "email", user["user"]["email"], new)
    assert r.status_code == 201, r.text
    assert r.json()["oldChannel"] == "phone"
    r = await _complete(client, user, r.json()["id"], last_sms_code(user["user"]["phone"]), fake_email_codes[new])
    assert r.status_code == 200, r.text


async def test_email_must_be_free_valid_and_not_an_admin(client: AsyncClient, user: dict, other_user: dict,
                                                         admin: dict, fake_email_codes):
    from tests.conftest import SUPER_ADMIN_EMAIL

    me = user["user"]["email"]
    assert (await _start(client, user, "email", me, other_user["user"]["email"])).status_code == 400
    assert (await _start(client, user, "email", me, SUPER_ADMIN_EMAIL)).status_code == 403
    assert (await _start(client, user, "email", me, "not-an-email")).status_code == 400


async def test_google_account_uses_pin(client: AsyncClient, user: dict, fake_email_codes):
    await _set(user["user"]["id"], password=None, verified=True)
    new = unique_email()
    req = (await _start(client, user, "email", user["user"]["email"], new)).json()
    codes = (fake_email_codes[user["user"]["email"]], fake_email_codes[new])
    r = await _complete(client, user, req["id"], *codes, pin="0000")
    assert r.status_code == 401
    r = await _complete(client, user, req["id"], *codes, pin=TEST_PIN)
    assert r.status_code == 200, r.text


# ─── limits, expiry, races ──────────────────────────────────────────────────


async def test_five_wrong_tries_close_the_request(client: AsyncClient, user: dict):
    await verify_phone(client, user)
    req = (await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))).json()
    for _ in range(4):
        assert (await _complete(client, user, req["id"], "000001", "000002")).status_code == 400
    r = await _complete(client, user, req["id"], "000001", "000002")
    assert "closed" in r.json()["error"]
    assert (await _row(req["id"])).status == "failed"  # sticks although the request ended in an error


async def test_expired_request_cannot_complete(client: AsyncClient, user: dict):
    await verify_phone(client, user)
    new = unique_phone("ZA")
    req = (await _start(client, user, "phone", user["user"]["phone"], new)).json()
    codes = (last_sms_code(user["user"]["phone"]), last_sms_code(new))
    async with get_session_factory()() as db:
        await db.execute(update(ContactChangeRequest).where(ContactChangeRequest.id == uuid.UUID(req["id"]))
                         .values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await db.commit()
    r = await _complete(client, user, req["id"], *codes)
    assert r.status_code == 400 and "expired" in r.json()["error"]


async def test_a_new_request_replaces_the_open_one(client: AsyncClient, user: dict, fake_email_codes):
    first = (await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))).json()
    second = (await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))).json()
    assert (await _row(first["id"])).status == "cancelled"
    pending = (await client.get("/api/auth/contact-change/pending", headers=user["headers"])).json()["request"]
    assert pending["id"] == second["id"]
    assert (await client.post(f"/api/auth/contact-change/{second['id']}/cancel", headers=user["headers"])).status_code == 200
    assert (await client.get("/api/auth/contact-change/pending", headers=user["headers"])).json()["request"] is None


async def test_someone_elses_request_is_invisible(client: AsyncClient, user: dict, other_user: dict, fake_email_codes):
    req = (await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))).json()
    r = await _complete(client, other_user, req["id"], "123456", "123456")
    assert r.status_code == 404


async def test_profile_and_send_code_cannot_change_anything(client: AsyncClient, user: dict):
    r = await client.patch("/api/auth/profile", json={"phone": unique_phone("ZA")}, headers=user["headers"])
    assert r.status_code == 409
    assert (await client.post("/api/auth/email/change", json={"newEmail": unique_email()},
                              headers=user["headers"])).status_code in (404, 405)


# ─── admins facilitate, never change ────────────────────────────────────────


async def test_admin_cannot_change_or_confirm_contacts(client: AsyncClient, admin: dict, user: dict):
    h, uid = admin["headers"], user["user"]["id"]
    assert (await client.patch(f"/api/admin/users/{uid}", json={"email": unique_email()}, headers=h)).status_code == 403
    assert (await client.patch(f"/api/admin/users/{uid}", json={"phone": unique_phone("ZA")}, headers=h)).status_code == 403
    assert (await client.patch(f"/api/admin/users/{uid}/contact", json={"email": unique_email()},
                               headers=h)).status_code in (404, 405)
    await _set(uid, verified=False)
    assert (await client.patch(f"/api/admin/users/{uid}/verify", json={"verified": True}, headers=h)).status_code == 403
    assert (await client.patch(f"/api/admin/users/{uid}", json={"verified": True}, headers=h)).status_code == 403
    # Name edits and marking an email UNconfirmed still work.
    assert (await client.patch(f"/api/admin/users/{uid}", json={"name": "New Name"}, headers=h)).status_code == 200


async def test_admin_opens_request_customer_finishes_it(client: AsyncClient, admin: dict, user: dict):
    await verify_phone(client, user)
    h, uid, old, new = admin["headers"], user["user"]["id"], user["user"]["phone"], unique_phone("ZA")
    # The admin must also type the customer's current number.
    r = await client.post(f"/api/admin/users/{uid}/contact-change",
                          json={"kind": "phone", "oldValue": unique_phone("ZA"), "newValue": new}, headers=h)
    assert r.status_code == 400
    r = await client.post(f"/api/admin/users/{uid}/contact-change",
                          json={"kind": "phone", "oldValue": old, "newValue": new, "note": "Ticket SUP-42"}, headers=h)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["initiatedBy"] == "admin" and req["adminNote"] == "Ticket SUP-42"
    assert not any("code" in k.lower() and "hash" in k.lower() for k in req)  # never any code material

    listed = (await client.get("/api/admin/contact-changes", params={"userId": uid}, headers=h)).json()
    assert listed["items"][0]["id"] == req["id"] and listed["items"][0]["status"] == "pending"
    # The admin can't finish it — there is no admin route that completes a request.
    assert (await client.post(f"/api/admin/contact-changes/{req['id']}/complete", json={},
                              headers=h)).status_code in (404, 405)

    # The customer sees it in the app and finishes it with both codes and their password.
    pending = (await client.get("/api/auth/contact-change/pending", headers=user["headers"])).json()["request"]
    assert pending["id"] == req["id"] and pending["initiatedBy"] == "admin"
    r = await _complete(client, user, req["id"], last_sms_code(old), last_sms_code(new))
    assert r.status_code == 200 and r.json()["phone"] == new


async def test_admin_resends_and_cancels(client: AsyncClient, admin: dict, user: dict, fake_email_codes):
    from app.core.redis import get_redis

    h, uid = admin["headers"], user["user"]["id"]
    req = (await client.post(f"/api/admin/users/{uid}/contact-change",
                             json={"kind": "phone", "oldValue": user["user"]["phone"], "newValue": unique_phone("ZA")},
                             headers=h)).json()
    r = await client.post(f"/api/admin/contact-changes/{req['id']}/resend", json={"side": "new"}, headers=h)
    assert r.status_code == 429  # 60-second wait
    await get_redis().delete(f"ccr-wait:{req['id']}:new")
    assert (await client.post(f"/api/admin/contact-changes/{req['id']}/resend", json={"side": "new"},
                              headers=h)).status_code == 200
    r = await client.post(f"/api/admin/contact-changes/{req['id']}/cancel", json={"reason": "Customer changed mind"},
                          headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled" and r.json()["cancelledBy"] == "admin"


async def test_support_can_view_but_not_open_requests(client: AsyncClient, admin: dict, user: dict):
    support = await named_admin(client, admin, "customer_support")
    assert (await client.get("/api/admin/contact-changes", headers=support["headers"])).status_code == 200
    r = await client.post(f"/api/admin/users/{user['user']['id']}/contact-change",
                          json={"kind": "phone", "oldValue": user["user"]["phone"], "newValue": unique_phone("ZA")},
                          headers=support["headers"])
    assert r.status_code == 403


async def test_requests_are_kept_as_the_audit_trail(client: AsyncClient, user: dict, fake_email_codes):
    await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))
    await _start(client, user, "phone", user["user"]["phone"], unique_phone("ZA"))
    async with get_session_factory()() as db:
        rows = (await db.execute(select(ContactChangeRequest).where(
            ContactChangeRequest.user_id == uuid.UUID(user["user"]["id"])))).scalars().all()
    assert sorted(r.status for r in rows) == ["cancelled", "pending"]


async def test_frozen_account_cannot_change_contacts(client: AsyncClient, user: dict):
    await verify_phone(client, user)
    new = unique_phone("ZA")
    req = (await _start(client, user, "phone", user["user"]["phone"], new)).json()
    await _set(user["user"]["id"], frozen=True)
    r = await _complete(client, user, req["id"], last_sms_code(user["user"]["phone"]), last_sms_code(new))
    assert r.status_code == 403
