"""Safeguarding banks: Access Bank for Southern Africa, Ecobank for West and East Africa.

Role
  Each country's customer money sits 1:1 in a segregated trust account at a licensed bank, registered as
  that country's custodian (Admin → Network → Custodians):
    Access Bank   South Africa, Botswana, Namibia, Zambia, Mozambique, Angola  (migration 0068, primary)
    Ecobank       West Africa (NG, GH, CFA countries, GN, SL, LR, GM, CV) and
                  East Africa (KE, UG, TZ, RW, BI, SS)                         (migration 0069, primary)
  Both start as `prospect` / `pending` and are activated country by country once the trust account is open.
  Card and bank top-ups settle from the acquirer (Stitch, DPO Pay) into the trust account;
  app.payments.card_topup.record_settlement moves them from the acquirer clearing account into
  treasury:local_bank:<CCY>.

Proof of reserve
  The trust account balance comes from the bank: today a daily statement recorded in Admin → Treasury
  (POST /api/admin/treasury/custodian-balances, source "statement"); later each bank's host-to-host /
  API statement feed (TODO(vendor-docs): Access Bank and Ecobank corporate API docs come with the account
  agreement; Ecobank publishes a developer portal). app.ledger.reserves and app.services.treasury_sync
  compare it with what customers are owed in that currency.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ledger import CustodianBalanceSnapshot
from app.models.platform import Custodian

BANK_NAMES = ("access bank%", "ecobank%")
NAME_LIKE = BANK_NAMES[0]  # kept for callers of the first version
STATEMENT_MAX_AGE = timedelta(hours=36)  # a daily statement, with a day's slack


async def custodians(db: AsyncSession) -> list[Custodian]:
    return list((await db.execute(select(Custodian).where(or_(*[Custodian.name.ilike(n) for n in BANK_NAMES]))
                                  .order_by(Custodian.country_code, Custodian.name))).scalars())


async def bank_balance(db: AsyncSession, currency: str) -> Decimal | None:
    """Sum of the latest statement balance of every safeguarding bank holding `currency`; None if none."""
    total, found = Decimal(0), False
    for c in await custodians(db):
        bal = (await db.execute(select(CustodianBalanceSnapshot.balance).where(
            CustodianBalanceSnapshot.custodian_id == c.id, CustodianBalanceSnapshot.currency == currency)
            .order_by(CustodianBalanceSnapshot.as_of.desc()).limit(1))).scalar_one_or_none()
        if bal is not None:
            total, found = total + Decimal(bal), True
    return total if found else None


async def overdue_statements(db: AsyncSession) -> list[dict]:
    """Active safeguarding banks with no statement balance in the last STATEMENT_MAX_AGE."""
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
