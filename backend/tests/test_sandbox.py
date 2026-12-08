"""The public developer sandbox (ENV=sandbox, app.core.sandbox): production's security settings, never a live provider,
fixed one-time codes instead of email / SMS, instant test business verification and POS Connect approval — and none
of it reachable outside the sandbox."""
import pytest
from httpx import AsyncClient
from pydantic import ValidationError

from app.core import sandbox
from app.core.config import Settings
from tests.conftest import signup_business
from tests.test_developer import _key
from tests.test_pos_connect import API, _checkout

BASE = {"DATABASE_URL": "postgresql://x/y", "SECRET_KEY": "k" * 40, "REDIS_URL": "redis://r", "ADMIN_API_KEY": "a" * 40,
        "ALLOWED_ORIGINS": "https://developers.bukkapay.com", "CARD_DATA_KEY": "c" * 44}


def _settings(monkeypatch, **over) -> Settings:
    monkeypatch.setenv("OWNER_EMAIL", "owner@example.com")
    for var in ("YELLOWCARD_ENV", "PAYNOW_MODE", "CARD_TOPUP_MODE", "ACQUIRER_ENV", "STITCH_WALLET_RAILS",
                "BULKSMS_TOKEN_ID", "SMILE_ID_PARTNER_ID", "SMILE_ID_SANDBOX", "RAIN_ENV", "STITCH_CLIENT_ID",
                "STITCH_CLIENT_SECRET", "BUKKAPAY_ACCOUNT_NUMBER", "DPO_COMPANY_TOKEN", "DPO_SERVICE_TYPE"):
        monkeypatch.delenv(var, raising=False)
    return Settings(_env_file=None, **{"ENV": "sandbox", **BASE, **over})


def test_sandbox_keeps_production_security_and_mock_providers(monkeypatch):
    s = _settings(monkeypatch)
    assert s.is_sandbox and s.strict and not s.is_production
    assert (s.yellowcard_env, s.paynow_mode, s.card_topup_mode, s.rain_env) == ("mock", "off", "off", "sandbox")
    assert s.stitch_wallet_rails is False
    with pytest.raises(ValidationError, match="SECRET_KEY|secret_key"):
        _settings(monkeypatch, SECRET_KEY="")


@pytest.mark.parametrize("over", [
    {"YELLOWCARD_ENV": "production"}, {"PAYNOW_MODE": "live"}, {"CARD_TOPUP_MODE": "live"}, {"ACQUIRER_ENV": "live"},
    {"STITCH_WALLET_RAILS": "true"}, {"BULKSMS_TOKEN_ID": "id"}, {"SMILE_ID_PARTNER_ID": "1", "SMILE_ID_SANDBOX": "false"},
    {"RAIN_ENV": "production"},
])
def test_sandbox_refuses_live_providers(monkeypatch, over):
    with pytest.raises(ValidationError, match="can't use live providers"):
        _settings(monkeypatch, **over)


async def test_sandbox_routes_are_404_outside_the_sandbox(client: AsyncClient, business_user: dict):
    assert (await client.get("/api/sandbox")).status_code == 404
    r = await client.post("/api/merchants", json={"businessName": "Real Shop", "businessType": "retail"},
                          headers=business_user["headers"])
    r = await client.post(f"/api/sandbox/merchants/{r.json()['id']}/verify", headers=business_user["headers"])
    assert r.status_code == 404


async def test_fixed_code_is_refused_outside_the_sandbox(client: AsyncClient, business_user: dict, monkeypatch):
    from app.integrations import supabase_auth

    monkeypatch.setattr(supabase_auth, "is_configured", lambda: False)
    r = await client.post("/api/auth/email/verify", json={"email": business_user["user"]["email"], "token": sandbox.CODE})
    assert r.status_code == 503  # no Supabase here, and the sandbox code means nothing outside the sandbox


async def test_sandbox_developer_journey(client: AsyncClient, monkeypatch):
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    info = (await client.get("/api/sandbox")).json()
    assert info["sandbox"] is True and info["code"] == sandbox.CODE

    owner = await signup_business(client, "Sandbox Grocer")
    email = owner["user"]["email"]
    assert (await client.post("/api/auth/otp/request", json={"email": email})).status_code == 200
    r = await client.post("/api/auth/email/verify", json={"email": email, "token": "123456"})
    assert r.status_code == 401
    r = await client.post("/api/auth/email/verify", json={"email": email, "token": sandbox.CODE})
    assert r.status_code == 200 and r.json()["user"]["verified"] is True, r.text

    mid = (await client.post("/api/merchants", json={"businessName": "Sandbox Grocer", "businessType": "retail"},
                             headers=owner["headers"])).json()["id"]
    stranger = await signup_business(client, "Someone Else")
    assert (await client.post(f"/api/sandbox/merchants/{mid}/verify", headers=stranger["headers"])).status_code in (403, 404)
    r = await client.post(f"/api/sandbox/merchants/{mid}/verify", headers=owner["headers"])
    assert r.status_code == 200 and r.json()["kybStatus"] == "approved", r.text

    r = await client.post(f"/api/merchants/{mid}/pos/apply", json={"posVendor": "Sim", "currencies": ["ZAR"]},
                          headers=owner["headers"])
    assert r.status_code == 201 and r.json()["status"] == "active", r.text  # approved at once in the sandbox
    st = (await client.post(f"/api/merchants/{mid}/pos/stores", json={"code": "JHB-001", "name": "Main"},
                            headers=owner["headers"])).json()
    await client.post(f"/api/merchants/{mid}/pos/stores/{st['id']}/terminals", json={"code": "TILL-07"},
                      headers=owner["headers"])
    key = (await _key(client, owner, mid, scopes=["pos:read", "pos:write", "pos:refund"], mode="test"))["key"]
    r = await client.post(f"{API}/transactions", json=_checkout(), headers={"Authorization": f"Bearer {key}",
                                                                            "Idempotency-Key": "sbx-1"})
    assert r.status_code == 201 and r.json()["status"] == "qr_generated", r.text


async def test_sandbox_phone_code_is_fixed_and_never_texted(client: AsyncClient, user: dict, monkeypatch):
    from app.integrations import bulksms

    async def _never(*a, **k):
        raise AssertionError("the sandbox must not send SMS")

    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(bulksms, "send_sms", _never)
    assert (await client.post("/api/auth/phone/send-code", json={}, headers=user["headers"])).status_code == 200
    r = await client.post("/api/auth/phone/verify", json={"code": sandbox.CODE}, headers=user["headers"])
    assert r.status_code == 200, r.text


async def test_mock_rail_opens_only_in_the_sandbox_and_tops_up(client: AsyncClient, user: dict, monkeypatch):
    from sqlalchemy import select

    from app.db.base import get_session_factory
    from app.models.platform import PaymentProvider, ProviderCountry

    async def _coverage() -> tuple[str, str]:
        async with get_session_factory()() as db:
            p = (await db.execute(select(PaymentProvider).where(PaymentProvider.code == sandbox.MOCK_RAIL))).scalar_one()
            za = (await db.execute(select(ProviderCountry).where(ProviderCountry.provider_id == p.id,
                                                                 ProviderCountry.country_code == "ZA"))).scalar_one()
            return p.status, za.status

    async def _open() -> list[str]:
        async with get_session_factory()() as db:
            out = await sandbox.open_mock_rails(db)
            await db.commit()
            return out

    before = await _coverage()
    assert await _open() == []  # not the sandbox: nothing changes
    assert await _coverage() == before
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    try:
        changes = await _open()
        assert await _coverage() == ("active", "live") and changes
        assert await _open() == []  # idempotent
        r = await client.post("/api/wallet/topup/yellowcard", json={"amount": "250.00", "channel": "bank"},
                              headers={**user["headers"], "Idempotency-Key": "sbx-topup-1"})
        assert r.status_code in (200, 201), r.text
        ref = r.json()["reference"]
        r = await client.post("/api/dev/yellowcard/simulate", json={"reference": ref, "status": "complete"},
                              headers=user["headers"])
        assert r.status_code == 200, r.text
        r = await client.get(f"/api/wallet/topup/yellowcard/{ref}", headers=user["headers"])
        assert r.json()["status"] == "completed", r.text
    finally:
        async with get_session_factory()() as db:  # leave the shared test database as seeded
            p = (await db.execute(select(PaymentProvider).where(PaymentProvider.code == sandbox.MOCK_RAIL))).scalar_one()
            p.status = before[0]
            for row in (await db.execute(select(ProviderCountry).where(ProviderCountry.provider_id == p.id))).scalars():
                if row.country_code == "ZA":
                    row.status = before[1]
            await db.commit()
