"""Security Centre: the real visitor IP (not Railway's proxy), per-visitor rate limits, automatic blocking after many
failed sign-ins (provider webhooks never blocked), manual blocks with lift, and the Security Officer role."""
from httpx import AsyncClient

from app.core.client_ip import from_headers
from app.core.redis import get_redis
from app.governance.permissions import ROLE_PERMISSIONS
from app.security import service as security


def test_visitor_ip_comes_from_railways_header_not_the_proxy():
    assert from_headers({"x-real-ip": "41.13.9.7"}, "100.64.0.2") == "41.13.9.7"
    # Without X-Real-IP: the right-most X-Forwarded-For entry (the left ones are client-controlled).
    assert from_headers({"x-forwarded-for": "6.6.6.6, 41.13.9.8"}, "100.64.0.2") == "41.13.9.8"
    assert from_headers({"x-real-ip": "not-an-ip"}, "10.0.0.1") == "10.0.0.1"
    assert from_headers({}, None) == "unknown"


def _ip(n: int) -> dict:
    return {"X-Real-IP": f"198.51.100.{n}"}


async def _clear(ip: str) -> None:
    await get_redis().delete(f"sec:fail:{ip}", f"sec:block:{ip}", f"sec:log:n:{ip}")


async def test_rate_limits_are_per_visitor(client: AsyncClient):
    """One visitor using up the sign-in allowance doesn't lock out everyone else."""
    for k in await get_redis().keys("ratelimit:auth-reset:*"):
        await get_redis().delete(k)
    body = {"email": "nobody@example.com", "code": "000000", "password": "x" * 12}
    for _ in range(10):
        await client.post("/api/auth/reset-password", json=body, headers=_ip(10))
    assert (await client.post("/api/auth/reset-password", json=body, headers=_ip(10))).status_code == 429
    assert (await client.post("/api/auth/reset-password", json=body, headers=_ip(11))).status_code != 429


async def test_many_failed_sign_ins_block_the_ip_but_never_webhooks(client: AsyncClient, admin: dict, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "security_autoblock_failures", 5)
    ip = "198.51.100.20"
    await _clear(ip)
    for k in await get_redis().keys("login_*"):
        await get_redis().delete(k)
    for i in range(5):
        r = await client.post("/api/auth/login", json={"email": f"attacker{i}@example.com", "password": "wrong-password"},
                              headers=_ip(20))
        assert r.status_code in (401, 429)
    r = await client.get("/api/public/countries", headers=_ip(20))
    assert r.status_code == 403 and r.json()["code"] == "ip_blocked"
    # Payment providers are never blocked, even from a blocked address.
    hook = await client.post("/api/webhooks/paynow", content=b"x", headers=_ip(20))
    assert "ip_blocked" not in hook.text
    assert (await client.get("/healthz", headers=_ip(20))).status_code == 200
    # Other visitors are fine.
    assert (await client.get("/api/public/countries", headers=_ip(21))).status_code == 200

    hq = admin["headers"]
    summary = (await client.get("/api/admin/security/summary", headers=hq)).json()
    assert summary["byKind"].get("login_failed", 0) >= 5 and summary["activeBlocks"] >= 1
    assert any(e["ip"] == ip for e in summary["topIps"])
    blocks = (await client.get("/api/admin/security/blocks", headers=hq)).json()
    auto = next(b for b in blocks if b["cidr"] == f"{ip}/32")
    assert auto["source"] == "auto" and auto["expiresAt"]
    r = await client.post(f"/api/admin/security/blocks/{auto['id']}/lift", headers=hq)
    assert r.status_code == 200 and r.json()["active"] is False
    assert (await client.get("/api/public/countries", headers=_ip(20))).status_code == 200
    events = (await client.get("/api/admin/security/events", params={"ip": ip}, headers=hq)).json()
    assert {"login_failed", "ip_auto_blocked", "blocked_request"} <= {e["kind"] for e in events}


async def test_manual_network_block_and_self_protection(client: AsyncClient, admin: dict):
    hq = {**admin["headers"], **_ip(30)}
    r = await client.post("/api/admin/security/blocks", json={"ip": "203.0.113.0/24", "reason": "Credential stuffing",
                                                               "hours": 2}, headers=hq)
    assert r.status_code == 201, r.text
    security.invalidate()
    assert (await client.get("/api/public/countries", headers={"X-Real-IP": "203.0.113.77"})).status_code == 403
    assert (await client.post("/api/admin/security/blocks", json={"ip": "198.51.100.30", "reason": "oops, me"},
                              headers=hq)).status_code == 400  # can't block yourself
    assert (await client.post("/api/admin/security/blocks", json={"ip": "10.0.0.0/8", "reason": "too big"},
                              headers=hq)).status_code == 400
    assert (await client.post(f"/api/admin/security/blocks/{r.json()['id']}/lift", headers=hq)).status_code == 200
    security.invalidate()
    assert (await client.get("/api/public/countries", headers={"X-Real-IP": "203.0.113.77"})).status_code == 200


def test_security_officer_role_is_least_privilege():
    so = ROLE_PERMISSIONS["security_officer"]
    assert {"security.view", "security.manage", "audit.view", "users.freeze"} <= so
    assert not so & {"admins.manage", "ledger.adjust_request", "fees.manage", "approvals.decide", "network.manage"}
    assert "security.manage" in ROLE_PERMISSIONS["super_admin"]


async def test_turnstile_human_check(client: AsyncClient, monkeypatch):
    from app.core.config import get_settings
    from app.security import turnstile

    body = {"email": "human-check@example.com", "password": "wrong-password-123"}
    web = {"Origin": "https://merchant.bukkapay.com", **_ip(40)}
    # Not configured: nothing changes.
    assert (await client.post("/api/auth/login", json=body, headers=web)).status_code == 401
    monkeypatch.setattr(get_settings(), "turnstile_secret_key", "test-secret")
    seen: list[str] = []

    async def fake_verify(token, ip):
        seen.append(token)
        return token == "good-token"

    monkeypatch.setattr(turnstile, "verify", fake_verify)
    r = await client.post("/api/auth/login", json=body, headers=web)
    assert r.status_code == 403 and r.json()["code"] == "human_check_required"
    r = await client.post("/api/auth/login", json=body, headers={**web, "X-Turnstile-Token": "bad-token"})
    assert r.status_code == 403 and r.json()["code"] == "human_check_failed"
    r = await client.post("/api/auth/login", json=body, headers={**web, "X-Turnstile-Token": "good-token"})
    assert r.status_code == 401  # passed the check; the password is still wrong
    # The mobile app (no browser Origin) isn't asked; it relies on lockouts and IP blocking.
    assert (await client.post("/api/auth/login", json=body, headers=_ip(41))).status_code == 401
    assert seen == ["bad-token", "good-token"]
