"""Changing email / mobile number (customer and admin), and the SMS log, BulkSMS webhook and admin SMS pages."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.models.sms import SmsMessage
from tests.conftest import SENT_SMS, TEST_PIN, unique_email, unique_phone, verify_phone
from tests.test_network import named_admin

pytestmark = pytest.mark.asyncio

EMAILED: dict[str, str] = {}


@pytest.fixture
def fake_email_codes(monkeypatch):
    """Supabase email codes, faked: the 'sent' code is remembered per address."""
    from app.integrations import supabase_auth

    async def _send(email: str) -> None:
        EMAILED[email] = f"{uuid.uuid4().int % 1_000_000:06d}"

    async def _verify(email: str, code: str) -> bool:
        return EMAILED.get(email) == code

    monkeypatch.setattr(supabase_auth, "is_configured", lambda: True)
    monkeypatch.setattr(supabase_auth, "send_email_otp", _send)
    monkeypatch.setattr(supabase_auth, "verify_email_otp", _verify)


@pytest.fixture
def webhook_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "bulksms_webhook_secret", "hook-secret-123")
    return "hook-secret-123"


async def _messages(**where) -> list[SmsMessage]:
    async with get_session_factory()() as db:
        stmt = select(SmsMessage).order_by(SmsMessage.created_at)
        for k, v in where.items():
            stmt = stmt.where(getattr(SmsMessage, k) == v)
        return list((await db.execute(stmt)).scalars().all())


# ─── customer: email ────────────────────────────────────────────────────────


async def test_customer_changes_email_with_password_and_code(client: AsyncClient, user: dict, fake_email_codes):
    new = unique_email()
    h = user["headers"]
    r = await client.post("/api/auth/email/change", json={"newEmail": new, "password": "wrong-password"}, headers=h)
    assert r.status_code == 403
    r = await client.post("/api/auth/email/change", json={"newEmail": new, "password": "password123"}, headers=h)
    assert r.status_code == 200, r.text
    assert new in EMAILED
    # Nothing changes until the code comes back.
    assert (await client.get("/api/auth/me", headers=h)).json()["email"] == user["user"]["email"]

    r = await client.post("/api/auth/email/change/verify", json={"code": "000000"}, headers=h)
    assert r.status_code == 400 and "tries left" in r.json()["error"]
    r = await client.post("/api/auth/email/change/verify", json={"code": EMAILED[new]}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == new and r.json()["verified"] is True
    # Signs in with the new address.
    r = await client.post("/api/auth/login", json={"email": new, "password": "password123"})
    assert r.status_code == 200, r.text


async def test_email_change_refuses_taken_and_admin_addresses(client: AsyncClient, user: dict, other_user: dict,
                                                              admin: dict, fake_email_codes):
    from tests.conftest import SUPER_ADMIN_EMAIL

    h = user["headers"]
    r = await client.post("/api/auth/email/change",
                          json={"newEmail": other_user["user"]["email"].upper(), "password": "password123"}, headers=h)
    assert r.status_code == 400 and "already used" in r.json()["error"]
    r = await client.post("/api/auth/email/change", json={"newEmail": SUPER_ADMIN_EMAIL, "password": "password123"},
                          headers=h)
    assert r.status_code == 403
    r = await client.post("/api/auth/email/change", json={"newEmail": "not-an-email", "password": "password123"},
                          headers=h)
    assert r.status_code == 400


# ─── admin: contact change ──────────────────────────────────────────────────


async def test_admin_cannot_edit_email_or_phone_through_plain_patch(client: AsyncClient, admin: dict, user: dict):
    r = await client.patch(f"/api/admin/users/{user['user']['id']}", json={"email": unique_email()},
                           headers=admin["headers"])
    assert r.status_code == 409
    r = await client.patch(f"/api/admin/users/{user['user']['id']}", json={"name": "Renamed By Admin"},
                           headers=admin["headers"])
    assert r.status_code == 200 and r.json()["name"] == "Renamed By Admin"


async def test_admin_contact_change_starts_unconfirmed(client: AsyncClient, admin: dict, user: dict):
    await verify_phone(client, user)
    old_phone = user["user"]["phone"]
    new_email, new_phone = unique_email(), unique_phone("ZA")
    r = await client.patch(f"/api/admin/users/{user['user']['id']}/contact",
                           json={"email": new_email.upper(), "phone": new_phone}, headers=admin["headers"])
    assert r.status_code == 200, r.text
    row = r.json()["user"]
    assert row["email"] == new_email and row["verified"] is False
    assert row["phone"] == new_phone and row["phoneVerified"] is False
    assert sorted(r.json()["changed"]) == ["email", "phone"]
    # The verified number that was on the account is told.
    assert any(to == old_phone and "changed" in body for to, body in SENT_SMS)

    # The customer must confirm the new number before it finds them.
    r = await client.get(f"/api/wallet/lookup/{new_phone}", headers=admin["headers"])
    assert r.status_code in (401, 403, 404)
    await verify_phone(client, {"user": {**user["user"], "phone": new_phone}, "headers": user["headers"]})


async def test_admin_release_phone(client: AsyncClient, admin: dict, user: dict, other_user: dict):
    r = await client.post(f"/api/admin/users/{user['user']['id']}/phone/release", headers=admin["headers"])
    assert r.status_code == 400  # not verified yet
    await verify_phone(client, user)
    r = await client.post(f"/api/admin/users/{user['user']['id']}/phone/release", headers=admin["headers"])
    assert r.status_code == 200 and r.json()["user"]["phoneVerified"] is False
    r = await client.get(f"/api/wallet/lookup/{user['user']['phone']}", headers=other_user["headers"])
    assert r.status_code == 404


async def test_contact_routes_are_dangerous():
    from app.governance.danger import DANGEROUS

    assert ("PATCH", "/users/{user_id}/contact") in DANGEROUS
    assert ("POST", "/users/{user_id}/phone/release") in DANGEROUS
    assert ("PUT", "/sms/settings") in DANGEROUS


# ─── SMS log, webhook, admin pages ──────────────────────────────────────────


async def test_codes_are_logged_without_their_body(client: AsyncClient, user: dict):
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])).status_code == 200
    rows = await _messages(user_id=uuid.UUID(user["user"]["id"]))
    assert len(rows) == 1
    m = rows[0]
    assert m.purpose == "phone_verification" and m.body is None and m.status == "accepted"
    assert m.provider_message_id and m.to_number == user["user"]["phone"]


async def test_failed_send_is_logged_even_though_the_request_fails(client: AsyncClient, user: dict, monkeypatch):
    from app.integrations import bulksms

    async def _refused(*a, **k):
        raise bulksms.SmsUnavailable("refused", "403: No credits")

    monkeypatch.setattr(bulksms, "send_sms", _refused)
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 503
    rows = await _messages(user_id=uuid.UUID(user["user"]["id"]))
    assert rows and rows[-1].status == "not_sent" and "No credits" in rows[-1].error


async def test_webhook_moves_status_forward_only_and_stores_replies(client: AsyncClient, user: dict, admin: dict,
                                                                    webhook_secret):
    await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    pid = (await _messages(user_id=uuid.UUID(user["user"]["id"])))[0].provider_message_id

    r = await client.post("/api/webhooks/bulksms/wrong", json=[])
    assert r.status_code == 404
    r = await client.post(f"/api/webhooks/bulksms/{webhook_secret}", json=[
        {"id": pid, "type": "SENT", "status": {"type": "DELIVERED", "subtype": None}, "creditCost": 1.5}])
    assert r.status_code == 200 and r.json()["applied"] == 1
    # A late SENT report never moves a delivered message back.
    r = await client.post(f"/api/webhooks/bulksms/{webhook_secret}", json=[
        {"id": pid, "type": "SENT", "status": {"type": "SENT"}}])
    assert r.json()["applied"] == 0
    m = (await _messages(provider_message_id=pid))[0]
    assert m.status == "delivered" and m.delivered_at is not None and str(m.credits) == "1.50"

    # A reply from the customer is kept and linked to them.
    reply_id = f"in-{uuid.uuid4().hex[:8]}"
    r = await client.post(f"/api/webhooks/bulksms/{webhook_secret}", json=[
        {"id": reply_id, "type": "RECEIVED", "from": user["user"]["phone"].lstrip("+"), "to": "+27870000000",
         "body": "STOP"}])
    assert r.json()["received"] == 1
    reply = (await _messages(provider_message_id=reply_id))[0]
    assert reply.direction == "in" and reply.body == "STOP" and str(reply.user_id) == user["user"]["id"]

    # The admin sees the message, its reports and the overview.
    h = admin["headers"]
    listed = (await client.get("/api/admin/sms/messages", params={"q": user["user"]["phone"]}, headers=h)).json()
    assert {i["status"] for i in listed["items"]} == {"delivered", "received"}
    events = (await client.get("/api/admin/sms/events", headers=h)).json()
    assert events["total"] >= 3 and any(e["kind"] == "received" for e in events["items"])
    ov = (await client.get("/api/admin/sms/overview", headers=h)).json()
    assert ov["configured"] is True and ov["webhookConfigured"] is True and ov["last7d"]["delivered"] >= 1
    assert ov["lastReportAt"]


async def test_admin_pauses_sms_and_codes_stop(client: AsyncClient, admin: dict, user: dict):
    h = admin["headers"]
    r = await client.put("/api/admin/sms/settings", json={"enabled": False, "routingGroup": "premium"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False and r.json()["routingGroup"] == "PREMIUM"
    r = await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])
    assert r.status_code == 503 and "paused" in r.json()["error"]
    assert (await _messages(user_id=uuid.UUID(user["user"]["id"])))[-1].status == "not_sent"
    r = await client.put("/api/admin/sms/settings", json={"routingGroup": "FAST"}, headers=h)
    assert r.status_code == 400
    assert (await client.put("/api/admin/sms/settings", json={"enabled": True}, headers=h)).status_code == 200
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])).status_code == 200


async def test_admin_test_send_and_refresh(client: AsyncClient, admin: dict, monkeypatch):
    from app.integrations import bulksms

    h = admin["headers"]
    assert (await client.post("/api/admin/sms/test", json={"to": "0821234567"}, headers=h)).status_code == 400
    number = unique_phone("ZA")
    r = await client.post("/api/admin/sms/test", json={"to": number}, headers=h)
    assert r.status_code == 200, r.text
    assert SENT_SMS[-1][0] == number
    m = (await _messages(to_number=number))[0]
    assert m.purpose == "admin_test" and m.body  # non-secret bodies are kept

    async def _lookup(mid):
        return {"id": mid, "status": {"type": "FAILED", "subtype": "BLOCKED"}, "creditCost": 0}

    monkeypatch.setattr(bulksms, "get_message", _lookup)
    r = await client.post(f"/api/admin/sms/messages/{m.id}/refresh", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "failed" and r.json()["statusDetail"] == "FAILED/BLOCKED"


async def test_sms_permissions(client: AsyncClient, admin: dict):
    support = await named_admin(client, admin, "customer_support")
    assert (await client.get("/api/admin/sms/messages", headers=support["headers"])).status_code == 200
    r = await client.put("/api/admin/sms/settings", json={"enabled": False}, headers=support["headers"])
    assert r.status_code == 403
    r = await client.post("/api/admin/sms/test", json={"to": unique_phone("ZA")}, headers=support["headers"])
    assert r.status_code == 403


async def test_customer_social_account_changes_email_with_pin(client: AsyncClient, user: dict, fake_email_codes):
    from sqlalchemy import update

    from app.models.user import User

    async with get_session_factory()() as db:  # a Google account: no password
        await db.execute(update(User).where(User.id == uuid.UUID(user["user"]["id"])).values(password=None))
        await db.commit()
    new = unique_email()
    r = await client.post("/api/auth/email/change", json={"newEmail": new, "pin": "0000"}, headers=user["headers"])
    assert r.status_code == 401
    r = await client.post("/api/auth/email/change", json={"newEmail": new, "pin": TEST_PIN}, headers=user["headers"])
    assert r.status_code == 200, r.text
