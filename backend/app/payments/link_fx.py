"""Multi-currency payment links.

The person who has to pay sees the link in their own currency: the creator
picks the payer's country (United Kingdom -> GBP, United States -> USD,
euro countries -> EUR, South Africa -> ZAR …, from the countries reference
data). The creator chooses where the money lands: their IB wallet (USD) or
their LB wallet (local currency). When the two differ, BukkaPay converts at
the live mid rate less a conversion spread (fee product
`fx_payment_link_conversion`, default 2%) — FX revenue — then takes the
usual payment-link fee in the receive currency. All Decimal.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.platform import Country
from app.models.reference import Currency

CENT = Decimal("0.01")
DEFAULT_SPREAD_PCT = Decimal("2.0")
PRODUCT = "fx_payment_link_conversion"


@dataclass
class Conversion:
    from_currency: str
    to_currency: str
    amount: Decimal          # what the payer paid (link currency)
    rate: Decimal            # 1 from = rate to (mid)
    gross: Decimal           # amount * rate
    spread: Decimal          # our FX revenue, to-currency
    receive: Decimal         # gross - spread (before the payment-link fee)

    def as_dict(self) -> dict:
        return {"fromCurrency": self.from_currency, "toCurrency": self.to_currency, "amount": str(self.amount),
                "rate": str(self.rate), "spread": str(self.spread), "receive": str(self.receive)}


async def payer_currency(db: AsyncSession, country: str) -> str:
    """The currency someone in `country` pays in (its own currency if we can price it, else USD)."""
    code = (country or "").upper()[:2]
    row = await db.get(Country, code)
    if row is None:
        raise ApiError("Unknown country")
    ccy = await db.get(Currency, row.default_currency)
    if ccy is None or ccy.status != "active":
        return "USD"
    return ccy.code


async def receive_currency(db: AsyncSession, user, receive_in: str | None) -> str:
    """'usd' -> the IB wallet (USD); 'local' -> the LB wallet (ZAR / BWP); default local when there is one."""
    from app.wallets import provisioning

    local = provisioning.local_currency_for(user.residence_country) if user else None
    if receive_in == "usd" or not local:
        return "USD"
    if receive_in not in (None, "", "local"):
        raise ApiError("Choose to get paid in USD or your local currency")
    return local


async def _spread_pct(db: AsyncSession, currency: str, country: str | None) -> Decimal:
    from app.models.platform import FeeSchedule
    from app.network import fees

    has_rule = (await db.execute(select(FeeSchedule.id).where(FeeSchedule.product == PRODUCT,
                                                               FeeSchedule.active.is_(True)).limit(1))).first()
    if not has_rule:
        return DEFAULT_SPREAD_PCT
    r = await fees.compute(db, PRODUCT, Decimal("100"), currency=currency, country=country)
    return r.fee  # % of 100 = the percentage


async def convert(db: AsyncSession, from_ccy: str, to_ccy: str, amount: Decimal, *, country: str | None = None
                  ) -> Conversion:
    from app.wallets import move

    if from_ccy == to_ccy:
        return Conversion(from_ccy, to_ccy, amount, Decimal(1), amount, Decimal("0.00"), amount)
    rate, _ = await move._rate(db, from_ccy, to_ccy)
    if rate <= 0:
        raise ApiError(f"We can't price {from_ccy} to {to_ccy} right now. Try again shortly.", status_code=409)
    gross = (amount * rate).quantize(CENT, rounding=ROUND_DOWN)
    spread = (gross * await _spread_pct(db, to_ccy, country) / 100).quantize(CENT)
    return Conversion(from_ccy, to_ccy, amount, rate, gross, spread, gross - spread)


async def fx_legs(db: AsyncSession, c: Conversion) -> list[posting.Leg]:
    """Bridge `amount` of from-currency (credited by these legs to the FX pool) into `receive`
    of to-currency left for the caller to credit; the spread is booked as FX revenue."""
    if c.from_currency == c.to_currency:
        return []
    legs = [posting.credit(await chart.sys_account(db, "SYS_FX_POOL", c.from_currency), c.amount),
            posting.debit(await chart.sys_account(db, "SYS_FX_POOL", c.to_currency), c.gross)]
    if c.spread > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_FX", c.to_currency), c.spread))
    return legs


async def wallet_for(db: AsyncSession, user_id, currency: str):
    from app.services.wallet_service import get_or_create_currency_card

    return await get_or_create_currency_card(db, user_id, currency)


__all__ = ["Conversion", "convert", "fx_legs", "payer_currency", "receive_currency", "wallet_for",
           "ledger_accounts"]


@dataclass
class PayIn:
    """Pay `target` of dst currency from a wallet in src currency (live rate + spread)."""
    src: str
    dst: str
    target: Decimal      # what the merchant / airline gets, dst
    amount: Decimal      # taken from the wallet, src
    rate: Decimal        # 1 src = rate dst (mid)
    gross: Decimal       # amount * rate, dst (>= target)
    spread: Decimal      # gross - target: FX revenue, dst

    def as_dict(self) -> dict:
        return {"currency": self.src, "amount": str(self.amount), "rate": str(self.rate), "spread": str(self.spread)}


async def pay_in(db: AsyncSession, src: str, dst: str, target: Decimal, *, product: str = "fx_travel_conversion",
                 country: str | None = None) -> PayIn:
    from decimal import ROUND_UP

    from app.wallets import move

    rate, _ = await move._rate(db, src, dst)
    if rate <= 0:
        raise ApiError(f"We can't price {src} to {dst} right now. Try again shortly.", status_code=409)
    pct = await _spread_for(db, product, dst, country)
    amount = (target / (rate * (1 - pct / 100))).quantize(CENT, rounding=ROUND_UP)
    gross = (amount * rate).quantize(CENT, rounding=ROUND_DOWN)
    while gross < target:  # rounding never leaves the payee short
        amount += CENT
        gross = (amount * rate).quantize(CENT, rounding=ROUND_DOWN)
    return PayIn(src, dst, target, amount, rate, gross, gross - target)


async def _spread_for(db: AsyncSession, product: str, currency: str, country: str | None) -> Decimal:
    from app.models.platform import FeeSchedule
    from app.network import fees

    has_rule = (await db.execute(select(FeeSchedule.id).where(FeeSchedule.product == product,
                                                               FeeSchedule.active.is_(True)).limit(1))).first()
    if not has_rule:
        return DEFAULT_SPREAD_PCT
    return (await fees.compute(db, product, Decimal("100"), currency=currency, country=country)).fee


async def pay_in_legs(db: AsyncSession, q: PayIn, wallet) -> list[posting.Leg]:
    """Wallet (src) -> FX pools -> `target` of dst left for the caller to credit; spread = FX revenue."""
    legs = [posting.debit(await ledger_accounts.wallet_account(db, wallet), q.amount),
            posting.credit(await chart.sys_account(db, "SYS_FX_POOL", q.src), q.amount),
            posting.debit(await chart.sys_account(db, "SYS_FX_POOL", q.dst), q.gross)]
    if q.spread > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_FX", q.dst), q.spread))
    return legs
