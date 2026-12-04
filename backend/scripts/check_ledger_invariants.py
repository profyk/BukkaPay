"""Check the whole-ledger invariants against ANY database, read-only (safe on a production replica).

    DATABASE_URL=postgresql://readonly_user@host/db python scripts/check_ledger_invariants.py

Never run the pytest suite against production: its setup drops and recreates every table.
This script only SELECTs, inside a READ ONLY transaction. Exit code 1 if any invariant is broken.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.ledger.invariants import INVARIANTS  # noqa: E402


async def main() -> int:
    url = os.environ["DATABASE_URL"]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    engine = create_async_engine(url)
    broken = {}
    async with engine.connect() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        entries = (await conn.execute(text("SELECT count(*) FROM journal_entries"))).scalar_one()
        for name, sql in INVARIANTS.items():
            n = (await conn.execute(text(sql))).scalar_one()
            print(f"{'OK ' if n == 0 else 'BAD'} {name}: {n}")
            if n:
                broken[name] = n
        await conn.rollback()
    await engine.dispose()
    print(f"{len(INVARIANTS)} invariants over {entries} journal entries: {'ALL HOLD' if not broken else 'BROKEN'}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
