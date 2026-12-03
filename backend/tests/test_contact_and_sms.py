"""Changing email / mobile number (customer and admin), and the SMS log, BulkSMS webhook and admin SMS pages."""
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.models.sms import SmsMessage
from tests.conftest import SENT_SMS, unique_phone, verify_phone
from tests.test_network import named_admin

pytestmark = pytest.mark.asyncio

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

    assert ("PATCH", "/users/{user_id}/contact") not in DANGEROUS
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


