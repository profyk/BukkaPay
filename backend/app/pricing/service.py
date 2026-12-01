"""Pricing policy, the monthly account fee, and revenue reporting.

Prices are fee rules (FeeSchedule, versioned: a change retires the old rule
and adds a new one, so every past charge keeps the rule it used). This module
adds the policy around them and the monthly account fee:

* One fee per customer per calendar month, taken from their main wallet
  (country default: ZA→ZAR, BW→BWP, ZW→USD; else the default wallet).
  The amount is the `account_monthly` fee rule for that currency/country/
  account type (personal or business).
* Never creates debt: if the wallet can't cover it, it's retried daily and
  waived at the end of the month. Waived too: new customers' free months,
  months with no activity (dormant accounts), unverified accounts and
  frozen accounts. Each decision is one row in account_fee_charges.
"""

from __future__ import annotations

import os
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.ledger import JournalEntry, JournalLine, LedgerAccount
from app.models.revenue import PricingSetting
from app.models.user import User
from app.network import fees

DEFAULTS: dict[str, dict] = {
    "account_fee": {
        "enabled": True,
        "free_months": 1,             # new customers pay nothing for their first N months
        "waive_inactive": True,       # no fee for a month with no transactions (dormant accounts)
        "min_kyc_level": 1,           # unverified accounts are never charged
        "last_retry_day": 25,         # after this day of the month, an unpaid fee is waived
        "charge_day": 1,              # first day of the month it's attempted
    },
    "fx": {
        "min_spread_bps": 50,           # every swap earns at least 0.5%, even if a pair is set lower
        "max_rate_age_hours": 24,       # swaps pause on a pair whose rate is older than this
        "reverse_window_hours": 24,     # converting back within this window is capped at the rate paid
        "max_swaps_per_day": 10,        # per customer
        # re-price pairs from live market rates every 30 s (FX_FEED_ENABLED=false to start with it off)
        "feed_enabled": os.environ.get("FX_FEED_ENABLED", "true").lower() == "true",
        "feed_buffer_bps": 30,          # shaded off the market mid to cover moves between refreshes
        "feed_max_move_pct": 3,         # bigger jump in one refresh: held for treasury, not applied
        "feed_stale_minutes": 10,       # with the feed on, swaps pause if rates are older than this
    },
    "agents": {
        "cash_in_commission_bps": 50,   # BukkaPay pays the agent 0.5% of cash-in (customer pays nothing)
        "cash_out_agent_share_pct": 60,  # the agent keeps 60% of the customer's cash-out fee
        "code_ttl_minutes": 30,
        "max_code_attempts": 5,
    },
}


async def get_setting(db: AsyncSession, key: str) -> dict:
    row = await db.get(PricingSetting, key)
    return {**DEFAULTS.get(key, {}), **(row.value if row else {})}


async def set_setting(db: AsyncSession, key: str, changes: dict, *, actor: str) -> dict:
    if key not in DEFAULTS:
        raise ApiError(f"Unknown pricing setting {key}", status_code=404)
    allowed = DEFAULTS[key]
    clean = {}
    for k, v in changes.items():
        if k not in allowed:
            raise ApiError(f"Unknown field {k}")
        default = allowed[k]
        if isinstance(default, bool):
            clean[k] = bool(v)
        elif isinstance(default, int):
            try:
                clean[k] = int(v)
            except (TypeError, ValueError) as e:
                raise ApiError(f"{k} must be a whole number") from e
            if clean[k] < 0:
                raise ApiError(f"{k} can't be negative")
    if "cash_out_agent_share_pct" in clean and clean["cash_out_agent_share_pct"] > 100:
        raise ApiError("The agent share can't be more than 100%")
    if "last_retry_day" in clean and not 1 <= clean["last_retry_day"] <= 28:
        raise ApiError("last_retry_day must be between 1 and 28")
    row = await db.get(PricingSetting, key, with_for_update=True)
    if row is None:
        row = PricingSetting(key=key, value={})
        db.add(row)
    row.value = {**(row.value or {}), **clean}
    row.updated_by = actor
    await db.flush()
    return {**allowed, **row.value}


# ─── customer plans: retired ───────────────────────────────────────────────
# Customers have no billing plan or monthly account fee (2026-12-01). Only
# merchants subscribe to plans (app.plans). Past account-fee rows stay as history.


async def my_plan(db: AsyncSession, user: User, *, now: datetime | None = None) -> dict:
    """Kept for older app versions: customers never have a monthly fee."""
    return {"enabled": False, "monthlyFee": "0.00", "currency": None, "freeUntil": None, "thisMonth": None,
            "nextChargeDate": None, "waivedWhen": []}


# ─── reporting & tools ──────────────────────────────────────────────────────

STREAMS = {
    "account_fee": "Monthly account fees", "card_capture": "Card fees", "card_maintenance_fee": "Card fees",
    "merchant_payment": "Merchant fees", "qr_payment": "Merchant fees", "payment_link_payment": "Payment link fees",
    "payout_settlement": "Payout fees & FX", "cross_border_debit": "Cross-border fees", "swap": "FX margin",
    "withdrawal": "Withdrawal fees", "agent_cash_out": "Cash-out fees", "trade_payment": "Trade escrow fees",
    "agent_cash_in": "Agent commissions (cost)", "merchant_plan": "Merchant plans",
}


async def revenue_report(db: AsyncSession, *, since: datetime) -> list[dict]:
    """Net revenue booked since `since`, by stream and currency (from the ledger).
    Costs booked to expense accounts (agent commissions) show as negative lines."""
    rows = (await db.execute(
        select(JournalEntry.kind, LedgerAccount.currency,
               func.sum(JournalLine.credit - JournalLine.debit))
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(LedgerAccount.type.in_(("revenue", "expense")), JournalEntry.posted_at >= since)
        .group_by(JournalEntry.kind, LedgerAccount.currency)
    )).all()
    out: dict[tuple[str, str], Decimal] = {}
    for kind, ccy, amount in rows:
        key = (STREAMS.get(kind, kind.replace("_", " ").capitalize()), ccy)
        out[key] = out.get(key, Decimal(0)) + Decimal(amount or 0)
    return [{"stream": s, "currency": c, "amount": f"{a:.2f}"} for (s, c), a in sorted(out.items()) if a != 0]


async def simulate(db: AsyncSession, *, product: str, amount: Decimal, currency: str, country: str | None,
                   method: str | None = None, customer_type: str | None = None) -> dict:
    r = await fees.compute(db, product, amount, currency=currency, country=country, method=method,
                           customer_type=customer_type)
    return {"product": product, "amount": f"{amount:.2f}", "currency": currency, "fee": f"{r.fee:.2f}",
            "ruleId": str(r.rule_id) if r.rule_id else None, "breakdown": r.breakdown}
