"""Whole-ledger invariants, run LAST (file name sorts after every other test) over everything the suite posted:
every money flow tested anywhere must leave the books consistent. A failure here means some flow broke
double-entry accounting even if its own test passed."""
import pytest
from sqlalchemy import text

from app.db.base import get_session_factory
from app.ledger.invariants import INVARIANTS

pytestmark = pytest.mark.asyncio


async def test_whole_ledger_invariants_hold_after_the_suite():
    broken = {}
    async with get_session_factory()() as db:
        posted = (await db.execute(text("SELECT count(*) FROM journal_entries"))).scalar_one()
        for name, sql in INVARIANTS.items():
            n = (await db.execute(text(sql))).scalar_one()
            if n:
                broken[name] = n
    assert not broken, f"Ledger invariants broken over {posted} entries: {broken}"
