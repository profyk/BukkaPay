"""Where the money is and how it moved, straight from the double-entry ledger.

Balances ("wallets"), per currency, never added across currencies:
  customer money   IB (USD) / LB (local) / other customer wallets, merchant wallets
  in flight        card holds, withdrawal holds (still customers' money)
  custody          Yellow Card (per currency), Rain USDC float, local bank, mobile money
  owed to partners card issuer payables, provider payables
  profits          revenue minus costs, by stream (BukkaPay's own money)
  FX positions     open positions in the FX pools (our conversion book)

Flows over a period (from journal lines on customer wallet accounts):
  deposits, withdrawals, sent locally, sent abroad, merchant payments,
  LB <-> IB moves, card spend split into in-store swipes / online / ATM.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cards import CardAuthorization, CardClearing
from app.models.ledger import JournalEntry, JournalLine, LedgerAccount
from app.models.wallet import WalletCard

ZERO = Decimal("0")

# account code prefix -> (group, label)
ACCOUNT_GROUPS: list[tuple[str, str, str]] = [
    ("card:holds:", "in_flight", "Card payments pending"),
    ("payout:holds:", "in_flight", "Withdrawals pending"),
    ("treasury:yellowcard:", "custody", "Yellow Card custody"),
    ("treasury:rain_usdc:", "custody", "Rain USDC float"),
    ("treasury:local_bank:", "custody", "Safeguarding trust account (Access Bank)"),
    ("treasury:zim_momo:", "custody", "Zimbabwe mobile money"),
    ("payable:card_issuer:", "payables", "Owed to the card issuer (Visa settlement)"),
    ("payable:", "payables", "Owed to partners"),
    ("fx:position:", "fx", "FX pool position"),
]

FLOW_KINDS: dict[str, tuple[str, ...]] = {
    "deposits": ("wallet_topup", "yellowcard_topup", "cash_in", "agent_cash_in", "card_topup"),
    "withdrawals": ("withdrawal", "yellowcard_withdrawal_hold", "agent_cash_out_hold", "agent_cash_out", "cash_out",
                    "merchant_withdrawal"),
    "withdrawals_returned": ("yellowcard_withdrawal_reversed",),
    "sent_local": ("p2p_transfer", "instant_payment", "payout_internal"),
    "sent_abroad": ("cross_border", "cross_border_debit", "payout_debit"),
    "merchant_payments": ("merchant_payment", "payment_link_payment", "trade_instant_payment", "trade_escrow_funded"),
    "wallet_moves": ("wallet_move", "own_wallet_move", "currency_swap"),
}
CHANNEL_GROUP = {"online": "online", "recurring": "online", "contactless": "in_store", "chip": "in_store",
                 "magstripe": "in_store", "wallet_token": "in_store", "atm": "atm"}


def _s(v) -> str:
    return f"{Decimal(v or 0):.2f}"


def _group(code: str) -> tuple[str, str] | None:
    for prefix, group, label in ACCOUNT_GROUPS:
        if code.startswith(prefix):
            return group, label
    return None


async def balances(db: AsyncSession) -> dict:
    out: dict = {"customer": [], "in_flight": [], "custody": [], "payables": [], "fx": [], "profits": {}}
    # Customer wallets by type (IB / LB / other) and merchants.
    for wtype, ccy, total, n in (await db.execute(
        select(WalletCard.wallet_type, WalletCard.currency, func.coalesce(func.sum(WalletCard.balance), 0), func.count())
        .group_by(WalletCard.wallet_type, WalletCard.currency)
    )).all():
        label = {"core_usd": "IB · International (USD)", "local_sub": "LB · Local"}.get(wtype, "Other customer wallets")
        out["customer"].append({"label": label, "walletType": wtype, "currency": ccy, "balance": _s(total), "count": n})
    merch = (await db.execute(
        select(LedgerAccount.currency, func.coalesce(func.sum(LedgerAccount.balance), 0), func.count())
        .where(LedgerAccount.merchant_id.is_not(None)).group_by(LedgerAccount.currency))).all()
    for ccy, total, n in merch:
        out["customer"].append({"label": "Merchant wallets", "walletType": "merchant", "currency": ccy,
                                "balance": _s(total), "count": n})

    rows = (await db.execute(select(LedgerAccount.code, LedgerAccount.name, LedgerAccount.type, LedgerAccount.currency,
                                    LedgerAccount.balance)
                             .where(LedgerAccount.wallet_card_id.is_(None), LedgerAccount.merchant_id.is_(None)))).all()
    grouped: dict = defaultdict(lambda: ZERO)
    profits: dict = defaultdict(lambda: {"revenue": ZERO, "costs": ZERO, "streams": defaultdict(lambda: ZERO)})
    for code, name, typ, ccy, bal in rows:
        bal = Decimal(bal or 0)
        if typ == "revenue":
            p = profits[ccy]
            p["revenue"] += bal
            p["streams"][name or code] += bal
            continue
        if typ == "expense":
            p = profits[ccy]
            p["costs"] += bal
            p["streams"][name or code] -= bal
            continue
        g = _group(code)
        if g is None or not bal:
            continue
        label = g[1]
        if code.startswith("payable:") and not code.startswith("payable:card_issuer:"):
            label = name or label
        grouped[(g[0], label, ccy)] += bal
    for (group, label, ccy), bal in sorted(grouped.items()):
        out[group].append({"label": label, "currency": ccy, "balance": _s(bal)})
    out["profits"] = {
        ccy: {"revenue": _s(p["revenue"]), "costs": _s(p["costs"]), "net": _s(p["revenue"] - p["costs"]),
              "streams": [{"stream": k, "amount": _s(v)} for k, v in sorted(p["streams"].items(), key=lambda x: -x[1])
                          if v]}
        for ccy, p in sorted(profits.items()) if p["revenue"] or p["costs"]
    }
    return out


async def flows(db: AsyncSession, *, since: datetime, until: datetime) -> dict:
    kinds = sorted({k for ks in FLOW_KINDS.values() for k in ks})
    per_kind = (await db.execute(
        select(JournalEntry.kind, JournalLine.currency, func.coalesce(func.sum(JournalLine.debit), 0),
               func.coalesce(func.sum(JournalLine.credit), 0), func.count(func.distinct(JournalEntry.id)))
        .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(JournalEntry.kind.in_(kinds), JournalEntry.posted_at >= since, JournalEntry.posted_at < until,
               (LedgerAccount.wallet_card_id.is_not(None)) | (LedgerAccount.merchant_id.is_not(None)))
        .group_by(JournalEntry.kind, JournalLine.currency)
    )).all()
    out: dict = {name: defaultdict(lambda: {"amount": ZERO, "count": 0}) for name in FLOW_KINDS}
    for kind, ccy, debit, credit, n in per_kind:
        for name, ks in FLOW_KINDS.items():
            if kind not in ks:
                continue
            # Money into customer wallets for deposits/returns; out of them for the rest.
            amount = Decimal(credit) if name in ("deposits", "withdrawals_returned") else Decimal(debit)
            if name == "wallet_moves":
                amount = Decimal(debit)
            out[name][ccy]["amount"] += amount
            out[name][ccy]["count"] += n
    # Card spend by channel (cleared captures), billing currency.
    cards: dict = defaultdict(lambda: defaultdict(lambda: {"amount": ZERO, "count": 0}))
    for channel, ccy, total, n in (await db.execute(
        select(CardAuthorization.channel, CardClearing.currency, func.coalesce(func.sum(CardClearing.amount), 0),
               func.count())
        .select_from(CardClearing).outerjoin(CardAuthorization, CardAuthorization.id == CardClearing.authorization_id)
        .where(CardClearing.kind == "capture", CardClearing.created_at >= since, CardClearing.created_at < until)
        .group_by(CardAuthorization.channel, CardClearing.currency)
    )).all():
        g = CHANNEL_GROUP.get(channel or "", "other")
        cards[g][ccy]["amount"] += Decimal(total)
        cards[g][ccy]["count"] += n
    refunds = (await db.execute(
        select(CardClearing.currency, func.coalesce(func.sum(CardClearing.amount), 0), func.count())
        .where(CardClearing.kind == "refund", CardClearing.created_at >= since, CardClearing.created_at < until)
        .group_by(CardClearing.currency))).all()

    def fmt(d):
        return [{"currency": c, "amount": _s(v["amount"]), "count": v["count"]} for c, v in sorted(d.items())]

    result = {name: fmt(d) for name, d in out.items()}
    result["card_spend"] = {g: fmt(d) for g, d in cards.items()}
    result["card_refunds"] = [{"currency": c, "amount": _s(a), "count": n} for c, a, n in refunds]
    return result
