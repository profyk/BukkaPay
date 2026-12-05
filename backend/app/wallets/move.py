"""Move money between a customer's own LB (local: ZAR/BWP) and IB (USD) wallets.

Replaces "swap" in the app: the customer sees the live market rate and a fee
added on top, never a spread hidden in the rate.

    rate     live market mid (app.services.fx_feed), or the admin pair rate if the feed is down
    fee      fee schedule `move_lb_to_ib` / `move_ib_to_lb` (percentage and/or flat, per country),
             charged in the source currency ON TOP of the amount moved
    receive  amount × rate

Ledger, one transaction, both wallets locked in id order (no deadlocks):
    Dr source wallet (S)   amount + fee     Cr wallet-move fee revenue (S)  fee
                                            Cr FX pool (S)                  amount
    Dr FX pool (T)         receive          Cr target wallet (T)            receive
The FX pool positions are what treasury rebalances (LB→IB moves mean local
money must become USDC at Rain: see app.services.reconciliation_treasury).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.enums import TransactionType
from app.models.user import User
from app.models.wallet import CurrencyCorridor, Transaction, WalletCard
from app.network import fees
from app.wallets import provisioning

CENT = Decimal("0.01")
RATE_DP = Decimal("0.000001")
MAX_MID_AGE = timedelta(minutes=30)
MAX_SLIPPAGE = Decimal("0.005")  # refuse if the customer would now get >0.5% less than they confirmed
MIN_AMOUNT = Decimal("1.00")


@dataclass
class MoveQuote:
    from_currency: str
    to_currency: str
    amount: Decimal       # moved, in from_currency
    fee: Decimal          # on top, in from_currency
    total: Decimal        # amount + fee (what leaves the source wallet)
    rate: Decimal         # 1 from_currency = rate to_currency
    receive: Decimal      # what arrives, in to_currency
    rate_source: str
    product: str

    def as_dict(self) -> dict:
        return {"fromCurrency": self.from_currency, "toCurrency": self.to_currency, "amount": str(self.amount),
                "fee": str(self.fee), "total": str(self.total), "rate": str(self.rate),
                "receive": str(self.receive), "rateSource": self.rate_source}


async def _rate(db: AsyncSession, src: str, dst: str) -> tuple[Decimal, str]:
    from app.core.redis import get_redis
    from app.services import fx_feed

    # Only what the 30-second feed stored (never a blocking fetch inside a payment request).
    raw = await get_redis().get(fx_feed.MIDS_KEY)
    cached = json.loads(raw) if raw else None
    if cached and cached.get("mids"):
        try:
            at = datetime.fromisoformat(cached["at"])
            mids = {k: Decimal(str(v)) for k, v in cached["mids"].items()}
            if datetime.now(UTC) - at <= MAX_MID_AGE and src in mids and dst in mids and mids[src] > 0:
                return (mids[dst] / mids[src]).quantize(RATE_DP, rounding=ROUND_DOWN), "market"
        except (KeyError, ValueError, TypeError):
            pass
    pair = (await db.execute(select(CurrencyCorridor).where(
        CurrencyCorridor.from_currency == src, CurrencyCorridor.to_currency == dst,
        CurrencyCorridor.is_active.is_(True)))).scalars().first()
    if pair is not None and pair.exchange_rate and pair.exchange_rate > 0:
        return Decimal(pair.exchange_rate).quantize(RATE_DP, rounding=ROUND_DOWN), "admin"
    reverse = (await db.execute(select(CurrencyCorridor).where(
        CurrencyCorridor.from_currency == dst, CurrencyCorridor.to_currency == src,
        CurrencyCorridor.is_active.is_(True)))).scalars().first()
    if reverse is not None and reverse.exchange_rate and reverse.exchange_rate > 0:
        return (Decimal(1) / Decimal(reverse.exchange_rate)).quantize(RATE_DP, rounding=ROUND_DOWN), "admin"
    raise ApiError(f"Moving {src} to {dst} isn't available right now: rates are updating. Try again shortly.",
                   status_code=409)


async def quote(db: AsyncSession, user: User, *, from_currency: str, to_currency: str, amount: Decimal) -> MoveQuote:
    src, dst = from_currency.upper(), to_currency.upper()
    if src == dst:
        raise ApiError("Choose two different wallets")
    local = provisioning.local_currency_for(user.residence_country)
    if {src, dst} != {local, provisioning.CORE_CURRENCY}:
        raise ApiError("You can move money between your local (LB) and USD (IB) wallets")
    amount = amount.quantize(CENT, rounding=ROUND_HALF_UP)
    if amount < MIN_AMOUNT:
        raise ApiError(f"The minimum is {src} {MIN_AMOUNT}")
    product = "move_lb_to_ib" if dst == provisioning.CORE_CURRENCY else "move_ib_to_lb"
    fee = (await fees.compute(db, product, amount, currency=src, country=user.residence_country)).fee
    fee = fee.quantize(CENT, rounding=ROUND_HALF_UP)
    rate, source = await _rate(db, src, dst)
    receive = (amount * rate).quantize(CENT, rounding=ROUND_DOWN)
    if receive <= 0:
        raise ApiError("Amount too small to move")
    return MoveQuote(src, dst, amount, fee, amount + fee, rate, receive, source, product)


async def execute(db: AsyncSession, user_id, *, from_currency: str, to_currency: str, amount: Decimal,
                  expected_receive: Decimal | None = None) -> dict:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    if user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    q = await quote(db, user, from_currency=from_currency, to_currency=to_currency, amount=amount)
    if expected_receive is not None and q.receive < expected_receive * (1 - MAX_SLIPPAGE):
        raise ApiError(f"The rate changed: you'd now get {q.to_currency} {q.receive}. Check the new amount.",
                       status_code=409)
    await provisioning.ensure_wallets(db, user, request_card=False)
    # Lock both wallets in id order (the same order everywhere → no deadlocks).
    rows = list((await db.execute(select(WalletCard).where(
        WalletCard.user_id == user.id, WalletCard.currency.in_((q.from_currency, q.to_currency)),
        WalletCard.wallet_type.in_((provisioning.CORE, provisioning.LOCAL)))
        .order_by(WalletCard.id).with_for_update())).scalars())
    src = next((w for w in rows if w.currency == q.from_currency), None)
    dst = next((w for w in rows if w.currency == q.to_currency), None)
    if src is None or dst is None:
        raise ApiError("Wallet not found", status_code=404)
    for w in (src, dst):
        if w.frozen or w.blocked:
            raise ApiError("This wallet is restricted", status_code=403)
    if src.balance < q.total:
        raise ApiError(f"Insufficient balance: you need {q.from_currency} {q.total} (including the "
                       f"{q.from_currency} {q.fee} fee)", status_code=409)
    # Own money between own wallets: not spending, so no spending limits apply. Card top-ups still on hold
    # stay in the wallet they landed in (the card spends from both wallets anyway), so the hold can't be
    # side-stepped by converting and withdrawing from the other wallet.
    from app.ledger import funds

    await funds.require(db, src, q.total, what="convert", outbound=True)

    legs = [posting.debit(await ledger_accounts.wallet_account(db, src), q.total),
            posting.credit(await chart.sys_account(db, "SYS_FX_POOL", q.from_currency), q.amount),
            posting.debit(await chart.sys_account(db, "SYS_FX_POOL", q.to_currency), q.receive),
            posting.credit(await ledger_accounts.wallet_account(db, dst), q.receive)]
    if q.fee > 0:
        legs.insert(1, posting.credit(await chart.sys_account(db, "SYS_REVENUE_FX", q.from_currency), q.fee))
    reference = "MOV-" + uuid.uuid4().hex[:10].upper()
    entry = await posting.post(db, kind="wallet_move", description=f"Move {q.from_currency}→{q.to_currency}",
                               legs=legs, details={"reference": reference, "product": q.product,
                                                   **json.loads(json.dumps(q.as_dict()))})
    label = f"{q.from_currency} → {q.to_currency}"
    db.add(Transaction(user_id=user.id, card_id=src.id, title=f"Moved to {q.to_currency} wallet ({label})",
                       category="wallet_move", amount=q.total, type=TransactionType.DEBIT, icon="swap-horizontal",
                       exchange_rate=q.rate, fee_amount=q.fee))
    db.add(Transaction(user_id=user.id, card_id=dst.id, title=f"From {q.from_currency} wallet ({label})",
                       category="wallet_move", amount=q.receive, type=TransactionType.CREDIT,
                       icon="swap-horizontal", exchange_rate=q.rate))
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, user.id, NotificationType.SUCCESS, f"Moved to your {q.to_currency} wallet",
        f"{q.from_currency} {q.amount} (+ {q.from_currency} {q.fee} fee) → {q.to_currency} {q.receive}.",
        related_id=reference, related_type="transfer")
    await db.flush()
    return {"reference": reference, "journalEntryId": str(entry.id), **q.as_dict(),
            "fromBalance": str(src.balance), "toBalance": str(dst.balance)}
