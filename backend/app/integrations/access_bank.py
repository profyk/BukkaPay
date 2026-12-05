"""Access Bank: the safeguarding (trust account) bank across Southern Africa.

Role
  Each country's customer money sits 1:1 in a segregated trust account at the local Access Bank
  subsidiary (South Africa, Botswana, Namibia, Zambia, Mozambique, Angola), registered as that country's
  primary custodian (Admin → Network → Custodians; seeded by migration 0068 as `prospect` / `pending`).
  Card and bank top-ups settle from the acquirer (Stitch, DPO Pay) straight into that trust account;
  app.payments.card_topup.record_settlement moves them from the acquirer clearing account into
  treasury:local_bank:<CCY>.

Proof of reserve
  The trust account's balance comes from the bank: today a daily statement recorded in
  Admin → Treasury (POST /api/admin/treasury/custodian-balances, source "statement"); later Access Bank's
  host-to-host / API statement feed (ACCESS_BANK_MODE=api, TODO(vendor-docs): Access Bank's corporate
  API docs and credentials come with the account agreement). app.ledger.reserves and
  app.services.treasury_sync compare it with what customers are owed in that currency.

This module flags trust accounts whose statement is overdue, so proof of reserve never silently relies
on an old number.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ledger import CustodianBalanceSnapshot
from app.models.platform import Custodian

NAME_LIKE = "access bank%"
STATEMENT_MAX_AGE = timedelta(hours=36)  # a daily statement, with a day's slack for weekends' first day


async def custodians(db: AsyncSession) -> list[Custodian]:
    return list((await db.execute(select(Custodian).where(Custodian.name.ilike(NAME_LIKE))
                                  .order_by(Custodian.country_code))).scalars())


async def overdue_statements(db: AsyncSession) -> list[dict]:
    """Active Access Bank custodians with no statement balance in the last STATEMENT_MAX_AGE."""
    now = datetime.now(UTC)
    out = []
    for c in await custodians(db):
        if c.status != "active":
            continue
        last = (await db.execute(select(func.max(CustodianBalanceSnapshot.as_of))
                                 .where(CustodianBalanceSnapshot.custodian_id == c.id))).scalar_one_or_none()
        if last is None or last < now - STATEMENT_MAX_AGE:
            out.append({"custodian": c.name, "country": c.country_code,
                        "lastStatement": last.isoformat() if last else None})
    return out
