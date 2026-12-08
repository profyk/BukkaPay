"""Build a brand-new BukkaPay database from the models (the sandbox, tests, local development).

The Alembic chain can't be replayed onto an empty database: migration 0001 alters a schema that predates it. A new
database is therefore built the way the test suite builds one — ``create_all`` from the models, the reference data
(currencies, countries, fees, feature flags…), then the same row-level security and database guards the migrations
install — and stamped at the current Alembic head, so later migrations apply normally.

    python -m app.db.bootstrap      # no-op unless the database is empty; refuses to run in production

The sandbox runs it before ``alembic upgrade head`` on every deploy.
"""
from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text


def guard_statements() -> list[str]:
    """Row-level security and database guards, in the order the migrations created them."""
    from app.db import (
        account_guard,
        admin_guard,
        board_guard,
        kyc_guard,
        regulatory_guard,
        rls,
        trade_compliance_guard,
        trade_guard,
    )

    return [
        # Deny-by-default RLS (migration 0022).
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') "
        "THEN CREATE ROLE anon NOLOGIN; END IF; END $$",
        rls.FUNCTION, rls.ENABLE,
        # Sole super admin (0024).
        admin_guard.SINGLE_SUPER_ADMIN_INDEX, admin_guard.FUNCTION, admin_guard.DROP_TRIGGER, admin_guard.TRIGGER,
        admin_guard.INVITES_NOT_SUPER, *admin_guard.INVITES_OWNER_ONLY_SUPER,
        # Admin and customer/business emails never overlap (0027).
        account_guard.ACCOUNT_TYPE_CHECK, account_guard.FUNCTION, *account_guard.TRIGGERS,
        # Append-only escrow history and trade receipts (0030).
        *trade_guard.TRIGGERS,
        # Identity records (0073), regulatory registers (0074), trade compliance (0075).
        *kyc_guard.STATEMENTS, *regulatory_guard.STATEMENTS, *trade_compliance_guard.STATEMENTS,
        # Boardroom (0045).
        *board_guard.STATEMENTS,
    ]


async def build(conn_factory) -> None:
    """Tables, reference data and guards on an empty database. ``conn_factory`` is ``engine.begin``."""
    import app.models  # noqa: F401  (every table on Base.metadata)
    from app.db.base import Base
    from app.reference.bootstrap import seed_reference_data

    async with conn_factory() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with conn_factory() as conn:
        await seed_reference_data(conn)
    async with conn_factory() as conn:
        for stmt in guard_statements():
            await conn.execute(text(stmt))


async def _is_empty() -> bool:
    from app.db.base import get_engine

    async with get_engine().connect() as conn:
        versioned = (await conn.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))).scalar()
        users = (await conn.execute(text("SELECT to_regclass('public.users') IS NOT NULL"))).scalar()
    if versioned:
        return False
    if users:
        raise SystemExit("The database has BukkaPay tables but no alembic_version: refusing to bootstrap over it")
    return True


async def _bootstrap() -> bool:
    from app.db.base import get_engine

    if not await _is_empty():
        return False
    engine = get_engine()
    await build(engine.begin)
    await engine.dispose()
    return True


def main() -> int:
    from app.core.config import get_settings

    if get_settings().is_production:
        print("bootstrap: refused in production (its database is migrated, never rebuilt)", file=sys.stderr)
        return 1
    if not asyncio.run(_bootstrap()):
        print("bootstrap: database already initialised; nothing to do")
        return 0
    from alembic.config import Config

    from alembic import command

    command.stamp(Config("alembic.ini"), "head")
    print("bootstrap: new database built from the models and stamped at the Alembic head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
