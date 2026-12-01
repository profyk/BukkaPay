"""Smart dual-wallet routing for card payments (one Rain USD card, two wallets).

Every personal customer in South Africa / Botswana has an IB wallet (USD,
funds the card) and an LB wallet (ZAR / BWP). At authorization we decide
which wallet pays, and when one wallet is short and auto-FX is on, the other
covers the rest:

Case A: local swipe (merchant currency == LB currency, priority local_first)
    LB pays the merchant's local amount 1:1 (no FX fee: the rate is the
    network's own, merchant_amount / billing amount). If LB is short, LB
    gives what it has and IB covers the local shortfall at our live rate +
    spread (the spread is BukkaPay FX revenue).

Case B: USD / foreign swipe (or priority usd_first)
    IB pays first. If IB is short, IB gives what it has and LB covers the
    USD shortfall at our live rate + spread, plus an FX volatility buffer
    (default 1.5%) that is held and released at clearing.

Combined funds short -> decline `insufficient_funds`. With auto-FX off only
the first wallet may pay.

All amounts are Decimal. The caller holds row locks on both wallets (IB then
LB: one deterministic order for every code path, so two payments can never
deadlock or double-spend).
"""

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.cards import IssuedCard
from app.models.wallet import WalletCard
from app.wallets import provisioning

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
LOCAL_FIRST, USD_FIRST = "local_first", "usd_first"


class Decline(Exception):
    def __init__(self, reason: str):
        self.reason = reason


@dataclass
class Leg:
    wallet: WalletCard
    hold: Decimal            # taken from the wallet now, wallet currency (incl. buffer)
    wallet_amount: Decimal   # what the payment costs this wallet, excl. buffer
    billing: Decimal         # the part of the card bill (billing currency) this wallet covers
    rate: Decimal | None     # 1 wallet ccy = rate billing ccy (None when same currency)
    spread: Decimal          # our FX revenue, billing currency
    buffer: Decimal = ZERO   # volatility buffer, wallet currency (released at clearing)

    @property
    def currency(self) -> str:
        return self.wallet.currency


@dataclass
class Plan:
    routing: str             # lb_first | ib_first
    legs: list[Leg] = field(default_factory=list)


def _up(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_UP)


def _down(v: Decimal) -> Decimal:
    return v.quantize(CENT, rounding=ROUND_DOWN)


def preferences(card: IssuedCard) -> tuple[bool, str]:
    c = card.controls or {}
    priority = c.get("priority") if c.get("priority") in (LOCAL_FIRST, USD_FIRST) else LOCAL_FIRST
    return bool(c.get("auto_fx", True)), priority


async def locked_wallets(db: AsyncSession, card: IssuedCard) -> tuple[WalletCard, WalletCard] | None:
    """(IB, LB) locked FOR UPDATE in that order, or None when the card is not
    a smart-routed IB card (legacy active-wallet cards keep the old path)."""
    rows = (
        await db.execute(
            select(WalletCard).where(WalletCard.user_id == card.user_id,
                                     WalletCard.wallet_type.in_((provisioning.CORE, provisioning.LOCAL)))
        )
    ).scalars().all()
    ib = next((w for w in rows if w.wallet_type == provisioning.CORE), None)
    lb = next((w for w in rows if w.wallet_type == provisioning.LOCAL), None)
    if ib is None or lb is None or card.wallet_card_id != ib.id or ib.currency != card.billing_currency:
        return None
    out = []
    for w in (ib, lb):  # deterministic order: IB then LB
        out.append((await db.execute(select(WalletCard).where(WalletCard.id == w.id).with_for_update()
                                     .execution_options(populate_existing=True))).scalar_one())
    return out[0], out[1]


def _usable(w: WalletCard) -> bool:
    return not (w.frozen or w.blocked or w.flagged)


async def plan(db: AsyncSession, *, card: IssuedCard, ib: WalletCard, lb: WalletCard, amount: Decimal,
               total: Decimal, merchant_amount: Decimal | None, merchant_currency: str | None) -> Plan:
    """`amount` = card bill excl. fee, `total` = incl. fee (billing currency)."""
    from app.services import swap_service

    auto_fx, priority = preferences(card)
    local_swipe = (priority == LOCAL_FIRST and merchant_currency and merchant_currency.upper() == lb.currency
                   and merchant_amount and merchant_amount > 0 and amount > 0)
    if local_swipe and _usable(lb):
        # Case A: the network's own rate, no FX fee on LB.
        need_local = _up(total * merchant_amount / amount)
        rate = (amount / merchant_amount).quantize(Decimal("0.00000001"))
        if lb.balance >= need_local:
            return Plan("lb_first", [Leg(lb, need_local, need_local, total, rate, ZERO)])
        if not auto_fx or not _usable(ib) or ib.balance <= 0:
            raise Decline("insufficient_funds")
        lb_take = max(lb.balance, ZERO)
        b1 = min(total, _down(lb_take * amount / merchant_amount)) if lb_take > 0 else ZERO
        if b1 <= 0:
            lb_take = ZERO  # dust: IB pays the whole bill
        b2 = total - b1
        short_local = need_local - lb_take
        try:
            q = await swap_service.quote_for_target(db, ib.currency, lb.currency, short_local)
        except ApiError as e:
            raise Decline("fx_unavailable") from e
        ib_need = max(q.amount, b2)
        if not _usable(ib) or ib.balance < ib_need:
            raise Decline("insufficient_funds")
        legs = [Leg(lb, lb_take, lb_take, b1, rate, ZERO)] if b1 > 0 else []
        legs.append(Leg(ib, ib_need, ib_need, b2, None, ib_need - b2))
        return Plan("lb_first", legs)

    # Case B: IB (USD) first.
    ib_take = max(ib.balance, ZERO) if _usable(ib) else ZERO
    if ib_take >= total:
        return Plan("ib_first", [Leg(ib, total, total, total, None, ZERO)])
    if not auto_fx or not _usable(lb) or lb.balance <= 0:
        raise Decline("insufficient_funds")
    b2 = total - ib_take
    try:
        q = await swap_service.quote_for_target(db, lb.currency, ib.currency, b2)
    except ApiError as e:
        raise Decline("fx_unavailable") from e
    if lb.balance < q.amount:
        raise Decline("insufficient_funds")
    pct = Decimal(str(get_settings().card_fx_buffer_pct))
    buffer = min(_up(q.amount * pct / 100), lb.balance - q.amount)
    legs = [Leg(ib, ib_take, ib_take, ib_take, None, ZERO)] if ib_take > 0 else []
    legs.append(Leg(lb, q.amount + buffer, q.amount, b2, q.rate, q.spread, buffer))
    return Plan("ib_first", legs)


def funding_summary(auth) -> dict:
    """What each wallet paid, for the customer's activity feed and admin."""
    legs = []
    if auth.wallet_currency:
        legs.append({"wallet": "IB" if auth.wallet_currency == "USD" else "LB", "currency": auth.wallet_currency,
                     "amount": str(auth.wallet_amount or ZERO), "billing": str(auth.primary_billing_amount or auth.amount),
                     "fx": auth.wallet_currency != auth.currency})
    if auth.secondary_wallet_currency:
        legs.append({"wallet": "IB" if auth.secondary_wallet_currency == "USD" else "LB",
                     "currency": auth.secondary_wallet_currency, "amount": str(auth.secondary_wallet_amount or ZERO),
                     "billing": str(auth.secondary_billing_amount or ZERO),
                     "fx": auth.secondary_wallet_currency != auth.currency})
    return {"routing": auth.routing, "legs": legs}
