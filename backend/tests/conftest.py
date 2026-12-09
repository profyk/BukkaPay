"""Test infrastructure: a real Postgres (schema created directly from the
current ORM models — this tests the app's end-state, not the migration
path; the migration itself is validated separately via its own dry-run
against a restored schema copy, see the plan) and fakeredis standing in
for Redis, since a real Redis server isn't available in every environment
this suite runs in.

Requires DATABASE_URL to point at a disposable Postgres (docker-compose
provides one; see docker-compose.yml). Tests use randomly-suffixed emails/
usernames rather than full per-test transactional isolation, so they're
safe to run against a shared schema without conflicting.
"""

import os
import uuid

import fakeredis.aioredis
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

os.environ.setdefault("DATABASE_URL", "postgresql://bukkapay:bukkapay@localhost:5432/bukkapay_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("FX_FEED_ENABLED", "false")  # tests set rates by hand; test_fx_feed turns it on
os.environ["ADMIN_API_KEY"] = "test-master-key"  # fixtures send this exact key
os.environ.setdefault("STITCH_WALLET_RAILS", "true")
os.environ.setdefault("CARD_ISSUER", "sandbox")  # the issuer-neutral card tests; Rain has its own tests  # legacy Stitch ledger tests still exercise those routes

import app.core.redis as redis_module

_fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
redis_module.get_redis = lambda: _fake_redis

import app.models  # noqa: F401 — registers every model on Base.metadata
from app.core.config import get_settings
from app.db.base import Base, get_engine

get_settings.cache_clear()


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _create_schema():
    engine = get_engine()
    async with engine.begin() as conn:
        from sqlalchemy import text as _text

        from app.db import trade_compliance_guard as _tcg

        for stmt in _tcg.DOWN[:3]:  # the reporting views depend on tables drop_all removes
            await conn.execute(_text(stmt))
        await conn.run_sync(Base.metadata.drop_all)
    # Same build as a new sandbox database (app.db.bootstrap): tables, reference data, RLS and the guards.
    from app.db import bootstrap

    await bootstrap.build(engine.begin)
    yield
    await engine.dispose()


@pytest_asyncio.fixture
async def client():
    from app.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    await _fake_redis.flushall()


# Payments require a transaction PIN (pin_service.verify_pin); every test
# user gets this one at signup.
TEST_PIN = "4826"


async def set_test_pin(client: AsyncClient, headers: dict) -> None:
    r = await client.post("/api/auth/pin", json={"newPin": TEST_PIN}, headers=headers)
    assert r.status_code == 200, r.text


@pytest_asyncio.fixture(autouse=True)
async def _reset_feature_flags():
    """Feature flags are global rows: every test starts from the seeded state."""
    from sqlalchemy.dialects.postgresql import insert

    from app.db.base import get_session_factory
    from app.features import catalogue
    from app.models.features import FeatureFlag

    async with get_session_factory()() as db:
        for row in catalogue.rows():
            stmt = insert(FeatureFlag).values(**row)
            await db.execute(stmt.on_conflict_do_update(index_elements=["key"],
                                                        set_={k: v for k, v in row.items() if k != "key"}))
        await db.commit()
    from app.features import gate

    gate.invalidate()  # the feature gate's few-second cache must not carry one test's switches into the next
    yield


# Text messages never leave the test run: BulkSMS is replaced by this outbox.
SENT_SMS: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def _fake_sms(monkeypatch):
    from app.integrations import bulksms

    async def _send(to: str, body: str, *, purpose: str = "general", **_kw) -> bulksms.Sent:
        SENT_SMS.append((to, body))
        return bulksms.Sent(message_id=f"test-{uuid.uuid4().hex[:12]}", status="accepted", credits=1.0)

    async def _profile() -> dict:
        return {"username": "bukkapay-test", "credits": {"balance": 500.0}}

    async def _lookup(message_id: str) -> None:
        return None

    SENT_SMS.clear()
    monkeypatch.setattr(bulksms, "is_configured", lambda: True)
    monkeypatch.setattr(bulksms, "send_sms", _send)
    monkeypatch.setattr(bulksms, "get_profile", _profile)  # no network calls from tests
    monkeypatch.setattr(bulksms, "get_message", _lookup)


# Supabase email codes, faked on request (fixture `fake_email_codes`): the "sent" code per address.
EMAILED: dict[str, str] = {}


@pytest.fixture
def fake_email_codes(monkeypatch):
    from app.integrations import supabase_auth

    async def _send(email: str) -> None:
        EMAILED[email] = f"{uuid.uuid4().int % 1_000_000:06d}"

    async def _verify(email: str, code: str) -> bool:
        if EMAILED.get(email) == code:
            EMAILED.pop(email)  # Supabase codes work once
            return True
        return False

    EMAILED.clear()
    monkeypatch.setattr(supabase_auth, "is_configured", lambda: True)
    monkeypatch.setattr(supabase_auth, "send_email_otp", _send)
    monkeypatch.setattr(supabase_auth, "verify_email_otp", _verify)
    return EMAILED


def last_sms_code(to: str | None = None) -> str:
    import re

    for number, body in reversed(SENT_SMS):
        if to is None or number == to:
            return re.search(r"\b(\d{6})\b", body).group(1)
    raise AssertionError(f"no code texted to {to}")


async def verify_phone(client: AsyncClient, account: dict) -> None:
    """Confirm the account's mobile number the way the app does (texted code)."""
    r = await client.post("/api/auth/phone/send-code", json={}, headers=account["headers"])
    assert r.status_code == 200, r.text
    r = await client.post("/api/auth/phone/verify", json={"code": last_sms_code(account["user"]["phone"])},
                          headers=account["headers"])
    assert r.status_code == 200, r.text


def unique_phone(country: str = "ZA") -> str:
    """A unique, valid mobile number for `country` (sign-up requires one from the country of residence)."""
    from app.governance.onboarding import MOBILE_RULES

    rule = MOBILE_RULES.get((country or "ZA").upper())
    tail = str(uuid.uuid4().int)
    if rule is None:
        return "+999" + tail[:9]
    first = rule.mobile_prefix[1] if rule.mobile_prefix.startswith("[") else rule.mobile_prefix[0]
    return "+" + rule.dial + first + tail[: rule.nsn_length - 1]


def unique_email() -> str:
    return f"test-{uuid.uuid4().hex[:10]}@example.com"


def unique_username() -> str:
    return f"user{uuid.uuid4().hex[:10]}"


@pytest_asyncio.fixture
async def user(client: AsyncClient) -> dict:
    """Signs up a fresh user and returns {token, user, headers}."""
    r = await client.post("/api/auth/signup", json={
        "name": "Test User", "email": unique_email(), "username": unique_username(),
        "password": "password123", "phone": unique_phone("ZA"), "residenceCountry": "ZA", "acceptTerms": True,
    })
    assert r.status_code == 201, r.text
    body = r.json()
    headers = {"Authorization": f"Bearer {body['token']}"}
    await set_test_pin(client, headers)
    return {"token": body["token"], "user": body["user"], "headers": headers}


async def signup_business(client: AsyncClient, name: str = "Biz Owner") -> dict:
    """A Business account (merchant dashboard sign-up), with a PIN set."""
    r = await client.post("/api/auth/signup", json={
        "name": name, "email": unique_email(), "username": unique_username(),
        "password": "password123", "phone": unique_phone("ZA"), "residenceCountry": "ZA", "acceptTerms": True, "app": "merchant",
    })
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["accountType"] == "business"
    headers = {"Authorization": f"Bearer {body['token']}"}
    await set_test_pin(client, headers)
    return {"token": body["token"], "user": body["user"], "headers": headers}


@pytest_asyncio.fixture
async def business_user(client: AsyncClient) -> dict:
    return await signup_business(client)


@pytest_asyncio.fixture
async def other_business_user(client: AsyncClient) -> dict:
    return await signup_business(client, "Other Biz")


@pytest_asyncio.fixture
async def funded_user(client: AsyncClient, user: dict) -> dict:
    r = await client.get("/api/cards", headers=user["headers"])
    card_id = r.json()[0]["id"]
    await fund_card(card_id, "1000.00")
    user["card_id"] = card_id
    return user


async def fund_card(card_id: str, amount: str) -> None:
    """Fund a wallet the way a real top-up does — a balanced ledger posting
    from a (test) provider clearing account — since balances can no longer
    be set directly."""
    from decimal import Decimal

    from app.db.base import get_session_factory
    from app.ledger import accounts, posting
    from app.models.wallet import WalletCard

    async with get_session_factory()() as db:
        card = await db.get(WalletCard, uuid.UUID(card_id))
        await posting.post(
            db, kind="test_funding", description="test funding",
            legs=[
                posting.debit(await accounts.provider_clearing(db, "test", card.currency), Decimal(amount)),
                posting.credit(await accounts.wallet_account(db, card), Decimal(amount)),
            ],
        )
        await db.commit()


@pytest_asyncio.fixture
async def other_user(client: AsyncClient) -> dict:
    """A second, independent user — distinct from `user`/`funded_user`, which
    share one underlying account since `funded_user` depends on `user`."""
    r = await client.post("/api/auth/signup", json={
        "name": "Other User", "email": unique_email(), "username": unique_username(),
        "password": "password123", "phone": unique_phone("ZA"), "residenceCountry": "ZA", "acceptTerms": True,
    })
    assert r.status_code == 201, r.text
    body = r.json()
    headers = {"Authorization": f"Bearer {body['token']}"}
    await set_test_pin(client, headers)
    return {"token": body["token"], "user": body["user"], "headers": headers}


from app.governance import owner as _owner  # noqa: E402

SUPER_ADMIN_EMAIL = _owner.OWNER_EMAIL  # the platform owner (sole super admin)
SUPER_ADMIN_PASSWORD = "password123"


@pytest_asyncio.fixture
async def admin(client: AsyncClient) -> dict:
    """Creates the first super admin (via master key, idempotent — only the
    first call in a test session actually creates it) and logs in."""
    master_headers = {"x-admin-token": "test-master-key"}
    r = await client.post("/api/admin/setup", json={
        "email": SUPER_ADMIN_EMAIL, "name": "Test Admin", "password": SUPER_ADMIN_PASSWORD,
    }, headers=master_headers)
    assert r.status_code in (201, 409), r.text

    r = await client.post(
        "/api/admin/auth/login", json={"email": SUPER_ADMIN_EMAIL, "password": SUPER_ADMIN_PASSWORD}
    )
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"token": token, "headers": {"Authorization": f"Bearer {token}"}, "master_headers": master_headers}


async def approve_kyc(u: dict) -> dict:
    """Identity-verified (compliance Tier 1): supplier payments go through trade compliance, which needs it."""
    import uuid as _uuid

    from sqlalchemy import text as _text

    from app.db.base import get_session_factory as _sf

    async with _sf()() as db:
        await db.execute(_text("UPDATE users SET kyc_status='approved', kyc_full_name=coalesce(kyc_full_name, name) "
                               "WHERE id=:i"), {"i": _uuid.UUID(u["user"]["id"])})
        await db.commit()
    return u



async def drain_outbox(rounds: int = 25) -> int:
    """Deliver every due outbox event. process_due stops at its 8-second budget, and in a full run earlier tests
    leave a backlog, so one call may not reach this test's event; keep going until nothing is left."""
    from app.db.base import get_session_factory as _sf
    from app.network import outbox as _outbox

    total = 0
    for _ in range(rounds):
        n = await _outbox.process_due(_sf(), limit=200)
        total += n
        if not n:
            break
    return total
