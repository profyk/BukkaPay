"""BukkaPay's revenue models: what we earn from, how it is priced, who pays,
and where it lands in the ledger. Customers never pay a subscription; only
merchants have plans. Figures always come from the ledger (revenue / expense
accounts), per currency, never added across currencies.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ledger import JournalEntry, JournalLine, LedgerAccount
from app.models.platform import FeeSchedule

# ledger family (revenue:<family>:CCY / expense:<family>:CCY) -> model
MODELS: list[dict] = [
    {"family": "fx", "label": "FX spread", "model": "Margin on the live mid rate",
     "payer": "Customers", "how": "LB ⇄ IB moves, deposit / withdrawal conversion, card payments in another "
     "currency (auto-FX), send-abroad", "products": ["fx_swap", "fx_deposit_conversion",
                                                    "fx_withdrawal_conversion", "cross_border", "payout"]},
    {"family": "fees", "label": "Transaction fees", "model": "Fixed and / or % per transaction",
     "payer": "Customers", "how": "LB ⇄ IB move fee (on top), send-abroad fee, card foreign-transaction / ATM "
     "fees, payment links", "products": ["move_lb_to_ib", "move_ib_to_lb", "cross_border", "payout",
                                         "card_foreign_transaction", "card_atm_withdrawal", "payment_link", "p2p"]},
    {"family": "card_fees", "label": "Card fees", "model": "Per card issued / per month on the card",
     "payer": "Customers", "how": "Card issuance and card maintenance (if priced)",
     "products": ["card_issuance", "card_maintenance"]},
    {"family": "interchange", "label": "Card interchange", "model": "Share of the Visa interchange per swipe",
     "payer": "Merchants' banks (via Visa / Rain)", "how": "Paid by Rain on card volume", "products": []},
    {"family": "withdrawal_fees", "label": "Withdrawal fees", "model": "Flat fee per withdrawal",
     "payer": "Customers", "how": "Bank / mobile-money withdrawals through Yellow Card", "products": ["withdrawal"]},
    {"family": "deposit_fees", "label": "Deposit fees", "model": "Fee per top-up (default free)",
     "payer": "Customers", "how": "Yellow Card top-ups", "products": ["deposit", "funding"]},
    {"family": "merchant_fees", "label": "Merchant fees (MDR)", "model": "% of each QR / link / checkout payment",
     "payer": "Merchants", "how": "Merchant QR payments and checkout", "products": ["merchant_payment"]},
    {"family": "subscriptions", "label": "Merchant plans", "model": "Monthly subscription",
     "payer": "Merchants only", "how": "Merchant plan catalogue (Admin → Merchant plans)", "products": []},
    {"family": "cashout", "label": "Cash-out fees (before agent fees)", "model": "History",
     "payer": "Customers", "how": "Older agent cash-outs; new ones book to Cash agent fees", "products": []},
    {"family": "agent_fees", "label": "Cash agent fees", "model": "Fixed fee per cash-in / cash-out (default R10)",
     "payer": "Customers (split 50/50 with the agent)", "how": "Deposits and withdrawals at spaza shops, SMEs and other "
     "agents; the agent keeps its half, BukkaPay books the other half", "products": ["cash_in", "cash_out"]},
    {"family": "escrow_fees", "label": "Trade escrow fees", "model": "% of escrowed trade",
     "payer": "Business buyers / sellers", "how": "AfCFTA trade escrow", "products": ["trade_escrow"]},
    {"family": "account_fees", "label": "Account fees (retired)", "model": "Retired 2026-12-01",
     "payer": "—", "how": "Customers no longer pay a monthly fee; history only", "products": []},
]
COSTS: list[dict] = [
    {"family": "agent_commission", "label": "Agent commissions", "how": "Paid to cash agents for cash-in / out"},
    {"family": "rail_fees", "label": "Payment rail costs", "how": "Yellow Card / bank / mobile-money fees we absorb"},
]
_LABEL = {m["family"]: m["label"] for m in MODELS} | {c["family"]: c["label"] for c in COSTS}


def _s(v: Decimal) -> str:
    return f"{v:.2f}"


async def _by_family(db: AsyncSession, since: datetime, until: datetime) -> dict:
    family = func.split_part(LedgerAccount.code, ":", 2).label("family")
    rows = (await db.execute(
        select(LedgerAccount.type, family, LedgerAccount.currency, JournalEntry.kind,
               func.sum(JournalLine.credit - JournalLine.debit))
        .join(JournalLine, JournalLine.account_id == LedgerAccount.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(LedgerAccount.type.in_(("revenue", "expense")), JournalEntry.posted_at >= since,
               JournalEntry.posted_at < until)
        .group_by(LedgerAccount.type, family, LedgerAccount.currency, JournalEntry.kind)
    )).all()
    out: dict = defaultdict(lambda: defaultdict(lambda: {"type": "revenue", "amount": Decimal(0),
                                                          "kinds": defaultdict(lambda: Decimal(0))}))
    for typ, fam, ccy, kind, amt in rows:
        amt = Decimal(amt or 0)
        cell = out[ccy][fam]
        cell["type"] = typ
        cell["amount"] += amt
        cell["kinds"][kind] += amt
    return out


async def overview(db: AsyncSession, *, days: int, now: datetime) -> dict:
    since, prev = now - timedelta(days=days), now - timedelta(days=2 * days)
    cur, before = await _by_family(db, since, now), await _by_family(db, prev, since)
    currencies = sorted(set(cur) | set(before))
    result = []
    for ccy in currencies:
        streams, revenue, costs = [], Decimal(0), Decimal(0)
        fams = set(cur.get(ccy, {})) | set(before.get(ccy, {}))
        for fam in fams:
            c = cur.get(ccy, {}).get(fam)
            b = before.get(ccy, {}).get(fam)
            amt = c["amount"] if c else Decimal(0)
            prev_amt = b["amount"] if b else Decimal(0)
            typ = (c or b)["type"]
            if typ == "expense":
                costs += -amt
            else:
                revenue += amt
            streams.append({"family": fam, "label": _LABEL.get(fam, fam.replace("_", " ").capitalize()),
                            "type": typ, "amount": _s(amt), "previous": _s(prev_amt),
                            "byActivity": sorted(({"kind": k, "amount": _s(v)} for k, v in (c["kinds"] if c else {}).items()
                                                  if v), key=lambda x: -abs(Decimal(x["amount"])))})
        streams.sort(key=lambda s: -Decimal(s["amount"]))
        # daily series of net revenue
        day = func.date_trunc("day", JournalEntry.posted_at).label("day")
        series = (await db.execute(
            select(day, func.sum(JournalLine.credit - JournalLine.debit))
            .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
            .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
            .where(LedgerAccount.type.in_(("revenue", "expense")), LedgerAccount.currency == ccy,
                   JournalEntry.posted_at >= since).group_by(day).order_by(day)
        )).all()
        result.append({"currency": ccy, "revenue": _s(revenue), "costs": _s(costs), "net": _s(revenue - costs),
                       "streams": streams,
                       "daily": [{"day": d.date().isoformat(), "net": _s(Decimal(v or 0))} for d, v in series]})
    return {"days": days, "since": since.isoformat(), "currencies": result, "models": MODELS, "costs": COSTS}


async def catalogue(db: AsyncSession, *, now: datetime) -> list[dict]:
    """Every priced product with its rules that are live now (the most specific wins at checkout)."""
    from app.models.platform import FEE_PRODUCTS

    rules = (await db.execute(select(FeeSchedule).where(FeeSchedule.active.is_(True))
                              .order_by(FeeSchedule.product, FeeSchedule.country_code, FeeSchedule.currency))).scalars()
    by_product: dict = defaultdict(list)
    for r in rules:
        if r.effective_to is not None and r.effective_to <= now:
            continue
        by_product[r.product].append({
            "id": str(r.id), "country": r.country_code, "currency": r.currency, "method": r.method,
            "customerType": r.customer_type, "percentage": str(r.percentage), "fixed": str(r.fixed),
            "cap": str(r.cap) if r.cap is not None else None,
            "minAmount": str(r.min_amount) if r.min_amount is not None else None,
            "maxAmount": str(r.max_amount) if r.max_amount is not None else None,
            "effectiveFrom": r.effective_from.isoformat() if r.effective_from else None,
            "scheduled": bool(r.effective_from and r.effective_from > now),
        })
    model_of = {p: m for m in MODELS for p in m["products"]}
    out = []
    for product in sorted(set(FEE_PRODUCTS) | set(by_product)):
        m = model_of.get(product)
        out.append({"product": product, "stream": m["label"] if m else None, "payer": m["payer"] if m else None,
                    "creatable": product in FEE_PRODUCTS, "rules": by_product.get(product, [])})
    return out
