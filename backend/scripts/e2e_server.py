"""Start the BukkaPay API for end-to-end (Playwright) tests, on a throwaway database.

    DATABASE_URL=postgresql://bukkapay@localhost:55432/bukkapay_e2e REDIS_URL=redis://localhost:6379/15 \
    python scripts/e2e_server.py --port 5055

It REFUSES to run unless ENV is not production, the database name ends in "_e2e" and the Redis URL names a
database number (it is flushed). Then it rebuilds the schema from the models exactly like the test suite
(reference data, RLS, ledger/admin/account/trade/board guards), seeds the E2E fixtures (Zimbabwe open as a
pilot, Paynow provider live in Zimbabwe, the Zimbabwe feature flag live) and serves the real app with uvicorn.

External providers are never contacted: PAYNOW_API_BASE and SUPABASE_URL point at e2e/fake-providers.mjs.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _guard() -> None:
    env = os.environ.get("ENV", "development").lower()
    db = os.environ.get("DATABASE_URL", "")
    redis = os.environ.get("REDIS_URL", "")
    if env == "production":
        sys.exit("e2e_server: refusing to run with ENV=production")
    if os.path.exists(".env"):
        # Settings read .env from the working directory: a developer's real provider keys must never load here.
        sys.exit("e2e_server: refusing: a .env file is in the working directory; run from e2e/ (see playwright.config.ts)")
    name = db.rsplit("/", 1)[-1].split("?")[0]
    if not name.endswith("_e2e"):
        sys.exit(f"e2e_server: refusing: database {name!r} must end in '_e2e' (it is wiped)")
    if not re.search(r"/\d+$", redis):
        sys.exit("e2e_server: refusing: REDIS_URL must name a database number, e.g. redis://localhost:6379/15")
    for var, allowed in (("YELLOWCARD_ENV", "mock"), ("PAYOUT_RAIL", "mock")):
        if os.environ.get(var, allowed) != allowed:
            sys.exit(f"e2e_server: refusing: {var} must be {allowed!r} in E2E runs")
    for var in ("PAYNOW_API_BASE", "SUPABASE_URL"):
        url = os.environ.get(var, "")
        if not url.startswith(("http://localhost", "http://127.0.0.1")):
            sys.exit(f"e2e_server: refusing: {var} must point at the local fake providers, got {url!r}")


async def _prepare() -> None:
    import redis.asyncio as aioredis
    from sqlalchemy import text

    import app.models  # noqa: F401
    from app.db import account_guard, admin_guard, board_guard, rls, trade_guard
    from app.db.base import Base, get_engine
    from app.reference.bootstrap import seed_reference_data

    r = aioredis.from_url(os.environ["REDIS_URL"])  # its own client: the app's lives in uvicorn's event loop
    await r.flushdb()
    await r.aclose()
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with engine.begin() as conn:
        await seed_reference_data(conn)
    async with engine.begin() as conn:
        await conn.execute(text("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') "
                                "THEN CREATE ROLE anon NOLOGIN; END IF; END $$"))
        await conn.execute(text(rls.FUNCTION))
        await conn.execute(text(rls.ENABLE))
        for stmt in (admin_guard.SINGLE_SUPER_ADMIN_INDEX, admin_guard.FUNCTION, admin_guard.DROP_TRIGGER,
                     admin_guard.TRIGGER, admin_guard.INVITES_NOT_SUPER, *admin_guard.INVITES_OWNER_ONLY_SUPER,
                     account_guard.ACCOUNT_TYPE_CHECK, account_guard.FUNCTION, *account_guard.TRIGGERS,
                     *trade_guard.TRIGGERS, *board_guard.STATEMENTS):
            await conn.execute(text(stmt))
    from sqlalchemy.dialects.postgresql import insert

    from app.features import catalogue
    from app.models.features import FeatureFlag

    async with engine.begin() as conn:
        for row in catalogue.rows():
            stmt = insert(FeatureFlag).values(**row)
            await conn.execute(stmt.on_conflict_do_update(index_elements=["key"],
                                                          set_={k: v for k, v in row.items() if k != "key"}))
        # E2E fixtures: Zimbabwe open as a pilot; Paynow active and live there; the Zimbabwe flag live.
        await conn.execute(text("UPDATE countries SET status='pilot' WHERE code='ZW'"))
        await conn.execute(text("UPDATE feature_flags SET status='live' WHERE key='provider.zimbabwe_psp'"))
        # Merchant global/bulk payouts on; Yellow Card (MOCK mode outside production) live in South Africa so a
        # test business can fund its balance with a simulated bank deposit.
        await conn.execute(text("UPDATE feature_flags SET status='live' WHERE key='merchant.global_payouts'"))
        await conn.execute(text("UPDATE payment_providers SET status='active' WHERE code='yellowcard'"))
        await conn.execute(text(
            "UPDATE provider_countries SET status='live' WHERE country_code='ZA' "
            "AND provider_id=(SELECT id FROM payment_providers WHERE code='yellowcard')"))
        await conn.execute(text(
            "INSERT INTO payment_providers (code, name, provider_type, country_code, currencies, methods, mode, "
            "status, webhook_status, limits) VALUES ('paynow', 'Paynow (Zimbabwe)', 'psp', 'ZW', '[\"USD\"]', "
            "'[\"mobile_money\", \"card\"]', 'sandbox', 'active', 'configured', '{}')"))
        await conn.execute(text(
            "INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status) "
            "SELECT id, 'ZW', '[\"collect_mobile_money\", \"collect_card\"]', '[\"USD\"]', 'live' "
            "FROM payment_providers WHERE code = 'paynow'"))
    await _seed_admins(engine)
    await engine.dispose()


async def _seed_admins(engine) -> None:
    """Admin console users for E2E (the super admin can only be the platform owner, so tests use real roles):
    compliance officer (MFA on, danger code set), customer support (narrow permissions), auditor (views all)."""
    from app.core.security import hash_secret
    from app.db.base import get_session_factory
    from app.governance.danger import hash_code
    from app.models.admin import AdminUser
    from app.models.enums import AdminRole

    password = os.environ.get("E2E_ADMIN_PASSWORD")
    if not password:
        return
    async with get_session_factory()() as db:
        db.add(AdminUser(email="compliance@e2e.test", name="E2E Compliance", password=hash_secret(password),
                         role=AdminRole.COMPLIANCE_OFFICER, is_active=True, mfa_enabled=True,
                         mfa_secret=os.environ["E2E_ADMIN_TOTP_SECRET"],
                         danger_code_hash=hash_code(os.environ["E2E_ADMIN_DANGER_CODE"])))
        db.add(AdminUser(email="support@e2e.test", name="E2E Support", password=hash_secret(password),
                         role=AdminRole.CUSTOMER_SUPPORT, is_active=True))
        db.add(AdminUser(email="auditor@e2e.test", name="E2E Auditor", password=hash_secret(password),
                         role=AdminRole.AUDITOR, is_active=True))
        await db.commit()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=5055)
    args = parser.parse_args()
    _guard()
    asyncio.run(_prepare())
    import uvicorn

    from app.main import create_app

    print(f"e2e_server: database ready; API on http://localhost:{args.port}", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
