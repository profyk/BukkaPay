"""Danger code: destructive admin actions need the admin's own code plus a
written reason, recorded in the audit log; wrong codes lock it."""

import uuid

import pytest
from httpx import AsyncClient

from app.core.redis import get_redis
from app.governance import danger
from tests.conftest import unique_email, unique_phone, unique_username

CODE = "482913"


async def _ops_admin(client: AsyncClient, admin: dict) -> dict:
    email = f"ops-{uuid.uuid4().hex[:8]}@example.com"
    r = await client.post("/api/admin/admins", json={"email": email, "name": "Ops", "password": "password123",
                                                     "role": "operations_admin"}, headers=admin["headers"])
    assert r.status_code == 201, r.text
    r = await client.post("/api/admin/auth/login", json={"email": email, "password": "password123"})
    assert r.status_code == 200, r.text
    return {"headers": {"Authorization": f"Bearer {r.json()['token']}"}, "id": r.json()["admin"]["id"]}


async def _customer(client: AsyncClient) -> dict:
    r = await client.post("/api/auth/signup", json={
        "name": "Danger Test", "email": unique_email(), "username": unique_username(),
        "password": "password123", "phone": unique_phone("ZA"), "residenceCountry": "ZA", "acceptTerms": True})
    assert r.status_code == 201, r.text
    return r.json()


async def _set_code(client: AsyncClient, ops: dict, code: str = CODE) -> None:
    r = await client.post("/api/admin/auth/danger-code", json={"code": code, "password": "password123"},
                          headers=ops["headers"])
    assert r.status_code == 200, r.text


async def test_destructive_action_needs_code_and_reason(client: AsyncClient, admin: dict):
    ops = await _ops_admin(client, admin)
    await _set_code(client, ops)
    me = (await client.get("/api/admin/auth/me", headers=ops["headers"])).json()
    assert me["dangerCodeSet"] is True and me["dangerCodeSetAt"]

    customer = await _customer(client)
    url = f"/api/admin/users/{customer['user']['id']}/freeze"

    r = await client.patch(url, json={"frozen": True}, headers=ops["headers"])
    assert r.status_code == 428 and r.json()["code"] == "danger_code_required"

    short = {**ops["headers"], "X-Danger-Code": CODE, "X-Danger-Reason": "because"}
    assert (await client.patch(url, json={"frozen": True}, headers=short)).status_code == 428

    wrong = {**ops["headers"], "X-Danger-Code": "111222", "X-Danger-Reason": "Fraud report from the bank"}
    r = await client.patch(url, json={"frozen": True}, headers=wrong)
    assert r.status_code == 403 and r.json()["code"] == "danger_code_invalid"

    ok = {**ops["headers"], "X-Danger-Code": CODE, "X-Danger-Reason": "Fraud report from the bank"}
    r = await client.patch(url, json={"frozen": True}, headers=ok)
    assert r.status_code == 200, r.text

    rows = (await client.get("/api/admin/audit", params={"action": "freeze", "limit": 50},
                             headers=admin["headers"])).json()
    row = next(x for x in rows if str(x.get("action", "")).endswith("/users/{user_id}/freeze")
               and (x.get("details") or {}).get("reason"))
    assert row["details"]["reason"] == "Fraud report from the bank"
    assert CODE not in str(row)


async def test_safe_actions_need_no_code(client: AsyncClient, admin: dict):
    ops = await _ops_admin(client, admin)
    await _set_code(client, ops)
    r = await client.get("/api/admin/users", headers=ops["headers"])
    assert r.status_code == 200


async def test_wrong_codes_lock_dangerous_actions(client: AsyncClient, admin: dict):
    ops = await _ops_admin(client, admin)
    await _set_code(client, ops)
    customer = await _customer(client)
    url = f"/api/admin/users/{customer['user']['id']}/freeze"
    wrong = {**ops["headers"], "X-Danger-Code": "135792", "X-Danger-Reason": "Testing the lockout rule"}
    statuses = [(await client.patch(url, json={"frozen": True}, headers=wrong)).status_code
                for _ in range(danger.MAX_FAILURES)]
    assert statuses[:-1] == [403] * (danger.MAX_FAILURES - 1) and statuses[-1] == 429
    ok = {**ops["headers"], "X-Danger-Code": CODE, "X-Danger-Reason": "Testing the lockout rule"}
    r = await client.patch(url, json={"frozen": True}, headers=ok)
    assert r.status_code == 429 and r.json()["code"] == "danger_code_locked"
    await get_redis().delete(f"danger_lock:{ops['id']}")


@pytest.mark.parametrize("code", ["12345", "123456", "000000", "abcdef", "987654321"])
async def test_weak_codes_rejected(client: AsyncClient, admin: dict, code: str):
    ops = await _ops_admin(client, admin)
    r = await client.post("/api/admin/auth/danger-code", json={"code": code, "password": "password123"},
                          headers=ops["headers"])
    assert r.status_code == 422


async def test_setting_code_needs_identity(client: AsyncClient, admin: dict):
    ops = await _ops_admin(client, admin)
    r = await client.post("/api/admin/auth/danger-code", json={"code": CODE, "password": "wrong-password"},
                          headers=ops["headers"])
    assert r.status_code == 403  # not 401: that signs the admin out of the panel


def test_every_delete_and_listed_route_is_dangerous():
    assert danger.is_dangerous("DELETE", "/anything/{id}")
    assert danger.is_dangerous("POST", "/cards/{card_id}/cancel")
    assert not danger.is_dangerous("GET", "/users")
    assert not danger.is_dangerous("POST", "/support/tickets")


def test_dangerous_routes_exist():
    """Every listed route must be a real admin route (catches typos and renames)."""
    from app.main import create_app

    app = create_app()

    def walk(routes):
        for r in routes:
            if hasattr(r, "effective_route_contexts"):
                yield from r.effective_route_contexts()
            else:
                yield r

    real = {(m, r.path.removeprefix("/api/admin")) for r in walk(app.routes)
            if getattr(r, "path", "").startswith("/api/admin") for m in getattr(r, "methods", ())}
    missing = danger.DANGEROUS - real
    assert not missing, missing
