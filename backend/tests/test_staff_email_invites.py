"""Merchant staff email invites: invite → email link → accept (new account with a password, or an existing Business
account with its password) → signed in with access to the business. Links are one-time, expire, can be resent
(old link dies), and personal accounts are told to use a work email."""
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.base import get_session_factory
from app.models.user import User
from tests.conftest import signup_business
from tests.test_network import signup


async def _business(client):
    owner = await signup_business(client, "Invite Bakery")
    mid = (await client.post("/api/merchants", json={"businessName": "Invite Bakery", "businessType": "retail"},
                             headers=owner["headers"])).json()["id"]
    return owner, mid


def _token(link: str) -> str:
    return parse_qs(urlparse(link).query)["token"][0]


async def _invite(client, owner, mid, email, role="cashier", name="Thandi"):
    r = await client.post(f"/api/merchants/{mid}/staff", json={"name": name, "email": email, "role": role},
                          headers=owner["headers"])
    assert r.status_code == 201, r.text
    assert r.json()["inviteLink"].startswith("https://merchant.bukkapay.com/invite?token=")
    return r.json()


async def test_new_person_accepts_sets_password_and_is_in(client: AsyncClient):
    owner, mid = await _business(client)
    email = f"cashier-{uuid.uuid4().hex[:8]}@example.com"
    inv = await _invite(client, owner, mid, email)
    assert inv["staff"]["email"] == email and inv["staff"]["status"] == "pending"
    token = _token(inv["inviteLink"])

    info = (await client.get(f"/api/public/staff-invites/{token}")).json()
    assert info["businessName"] == "Invite Bakery" and info["account"] == "none" and info["roleLabel"] == "Cashier"
    assert (await client.post(f"/api/public/staff-invites/{token}/accept",
                              json={"password": "short", "acceptTerms": True})).status_code == 400
    assert (await client.post(f"/api/public/staff-invites/{token}/accept",
                              json={"password": "a-strong-passw0rd", "acceptTerms": False})).status_code == 400
    r = await client.post(f"/api/public/staff-invites/{token}/accept",
                          json={"password": "a-strong-passw0rd", "name": "Thandi M", "acceptTerms": True})
    assert r.status_code == 201, r.text
    assert r.json()["merchantId"] == mid and r.json()["token"]
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    # Signed in as a verified Business account with access to the business.
    assert (await client.get(f"/api/merchants/{mid}/staff", headers=headers)).status_code == 200
    async with get_session_factory()() as db:
        u = (await db.execute(select(User).where(User.email == email))).scalar_one()
        assert u.account_type == "business" and u.verified is True and u.name == "Thandi M"
    # The link works once.
    assert (await client.post(f"/api/public/staff-invites/{token}/accept",
                              json={"password": "a-strong-passw0rd", "acceptTerms": True})).status_code == 404
    # The usual sign-in works with the new password.
    login = await client.post("/api/auth/login", json={"email": email, "password": "a-strong-passw0rd", "app": "merchant"})
    assert login.status_code == 200
    listed = (await client.get(f"/api/merchants/{mid}/staff", headers=owner["headers"])).json()
    assert any(s["email"] == email and s["status"] == "active" for s in listed)


async def test_existing_business_account_uses_its_password(client: AsyncClient):
    owner, mid = await _business(client)
    other = await signup_business(client, "Other Shop")
    inv = await _invite(client, owner, mid, other["user"]["email"], role="finance")
    token = _token(inv["inviteLink"])
    assert (await client.get(f"/api/public/staff-invites/{token}")).json()["account"] == "business"
    assert (await client.post(f"/api/public/staff-invites/{token}/accept", json={"password": "wrong-one-123"})).status_code == 401
    pw = "password123"  # signup_business's password
    r = await client.post(f"/api/public/staff-invites/{token}/accept", json={"password": pw})
    assert r.status_code == 201, r.text


async def test_personal_email_resend_expiry_and_cancel(client: AsyncClient):
    owner, mid = await _business(client)
    personal = await signup(client)
    inv = await _invite(client, owner, mid, personal["user"]["email"])
    token = _token(inv["inviteLink"])
    assert (await client.get(f"/api/public/staff-invites/{token}")).json()["account"] == "personal"
    r = await client.post(f"/api/public/staff-invites/{token}/accept", json={"password": "whatever-123"})
    assert r.status_code == 409 and "work email" in r.json()["error"]

    # Resend: new link, the old one stops working.
    email = f"late-{uuid.uuid4().hex[:8]}@example.com"
    inv = await _invite(client, owner, mid, email)
    old = _token(inv["inviteLink"])
    sid = inv["staff"]["id"]
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE merchant_staff SET invite_sent_at = now() - interval '5 minutes' WHERE id = :i"),
                         {"i": uuid.UUID(sid)})
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/staff/{sid}/resend", headers=owner["headers"])
    assert r.status_code == 200, r.text
    new = _token(r.json()["inviteLink"])
    assert new != old and (await client.get(f"/api/public/staff-invites/{old}")).status_code == 404
    assert (await client.post(f"/api/merchants/{mid}/staff/{sid}/resend", headers=owner["headers"])).status_code == 429

    # Expired.
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE merchant_staff SET invite_expires_at = :t WHERE id = :i"),
                         {"t": datetime.now(UTC) - timedelta(minutes=1), "i": uuid.UUID(sid)})
        await db.commit()
    assert (await client.get(f"/api/public/staff-invites/{new}")).json()["status"] == "expired"
    assert (await client.post(f"/api/public/staff-invites/{new}/accept",
                              json={"password": "a-strong-passw0rd", "acceptTerms": True})).status_code == 410

    # Cancelled.
    inv = await _invite(client, owner, mid, f"gone-{uuid.uuid4().hex[:8]}@example.com")
    assert (await client.delete(f"/api/merchants/{mid}/staff/{inv['staff']['id']}", headers=owner["headers"])).status_code == 200
    r = await client.post(f"/api/public/staff-invites/{_token(inv['inviteLink'])}/accept",
                          json={"password": "a-strong-passw0rd", "acceptTerms": True})
    assert r.status_code == 410


async def test_only_managers_invite_and_no_duplicates(client: AsyncClient):
    owner, mid = await _business(client)
    stranger = await signup_business(client, "Stranger Co")
    r = await client.post(f"/api/merchants/{mid}/staff", json={"name": "X", "email": "x@example.com", "role": "cashier"},
                          headers=stranger["headers"])
    assert r.status_code in (403, 404)
    assert (await client.post(f"/api/merchants/{mid}/staff", json={"name": "X", "email": "not-an-email"},
                              headers=owner["headers"])).status_code == 400
    assert (await client.post(f"/api/merchants/{mid}/staff", json={"name": "Me", "email": owner["user"]["email"]},
                              headers=owner["headers"])).status_code == 400
    email = f"dup-{uuid.uuid4().hex[:8]}@example.com"
    a = await _invite(client, owner, mid, email)
    b = await _invite(client, owner, mid, email)  # inviting again re-sends the same invite
    assert a["staff"]["id"] == b["staff"]["id"] and _token(a["inviteLink"]) != _token(b["inviteLink"])
