"""Treasury custody monitor and Rain collateral rebalancer.

Custody model
-------------
* Client money is safeguarded at Yellow Card: local fiat (ZAR, BWP) for LB
  balances and USDC/USDT for IB (USD) balances.
* Rain holds no customer balances, only a pooled USDC settlement collateral
  sized at RAIN_COLLATERAL_TARGET_PCT (default 15%) of total USD liabilities,
  which Rain draws on to settle Visa clearing each day.

Every 10 minutes the worker compares the USD liabilities in our ledger with
Rain's collateral and Yellow Card's USD custody:

* Rain below RAIN_COLLATERAL_MIN_RATIO (default 30%) of its target: send
  USDC from Yellow Card custody to Rain's collateral address to restore the
  target. With TREASURY_REBALANCE_MODE=alert (the default, and always until
  Yellow Card's stablecoin transfer is connected for live use) the run is
  logged as `pending` with the exact amount, address and network, and admins
  are alerted to send it; an admin marks it completed with the transfer
  reference, which books it in the ledger.
* Liabilities greater than Yellow Card + Rain balances: `alert` (a
  safeguarding shortfall, never ignored).

Balances come from the latest custodian balance snapshot recorded for Rain /
Yellow Card (statement or API), falling back to our ledger's book balance of
the treasury accounts. All money is Decimal.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.ledger import chart, posting
from app.models.cards import TreasuryRebalanceLog
from app.models.ledger import CustodianBalanceSnapshot, LedgerAccount
from app.models.platform import Custodian
from app.models.wallet import WalletCard

ZERO = Decimal("0")
MICRO = Decimal("0.000001")
QUIET = timedelta(hours=1)  # an `ok` check is logged at most hourly


@dataclass
class Snapshot:
    liabilities: dict[str, Decimal]           # customer money we owe, per currency (wallets + holds)
    usd_liabilities: Decimal
    target_collateral: Decimal
    rain_balance: Decimal
    yellowcard: dict[str, Decimal]            # Yellow Card custody per currency
    source: str                               # provider | ledger
    sources: dict[str, str] = field(default_factory=dict)
    # Safeguarding trust accounts at the custodian bank (Access Bank) per local currency.
    bank: dict[str, Decimal] = field(default_factory=dict)

    @property
    def ratio(self) -> Decimal:
        if self.target_collateral <= 0:
            return Decimal("1")
        return (self.rain_balance / self.target_collateral).quantize(Decimal("0.0001"))

    @property
    def yellowcard_usd(self) -> Decimal:
        return self.yellowcard.get("USD", ZERO)

    @property
    def usd_coverage_gap(self) -> Decimal:
        """> 0 when USD liabilities exceed what Yellow Card + Rain hold."""
        return max(ZERO, self.usd_liabilities - self.yellowcard_usd - self.rain_balance)

    def local_gaps(self) -> dict[str, Decimal]:
        """Local-currency liabilities not covered by the safeguarding bank + Yellow Card together."""
        out = {}
        for c, amt in self.liabilities.items():
            gap = amt - self.yellowcard.get(c, ZERO) - self.bank.get(c, ZERO)
            if c != "USD" and gap > 0:
                out[c] = gap
        return out

    def as_dict(self) -> dict:
        return {
            "liabilities": {c: str(v) for c, v in sorted(self.liabilities.items())},
            "usdLiabilities": str(self.usd_liabilities), "targetCollateral": str(self.target_collateral),
            "rainBalance": str(self.rain_balance), "yellowcard": {c: str(v) for c, v in sorted(self.yellowcard.items())},
            "safeguardingBank": {c: str(v) for c, v in sorted(self.bank.items())},
            "collateralRatio": str(self.ratio), "minRatio": str(get_settings().rain_collateral_min_ratio),
            "targetPct": str(get_settings().rain_collateral_target_pct),
            "usdCoverageGap": str(self.usd_coverage_gap), "localGaps": {c: str(v) for c, v in self.local_gaps().items()},
            "source": self.source, "sources": self.sources,
            "mode": get_settings().treasury_rebalance_mode,
            "collateralAddress": get_settings().rain_collateral_address,
            "collateralNetwork": get_settings().rain_collateral_network,
        }


async def _liabilities(db: AsyncSession) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    for ccy, amt in (await db.execute(
        select(WalletCard.currency, func.coalesce(func.sum(WalletCard.balance), 0)).group_by(WalletCard.currency)
    )).all():
        out[ccy] = out.get(ccy, ZERO) + Decimal(amt)
    # Money already taken from wallets but still owed to customers or the card network.
    for ccy, amt in (await db.execute(
        select(LedgerAccount.currency, func.coalesce(func.sum(LedgerAccount.balance), 0))
        .where(LedgerAccount.code.like("card:holds:%") | LedgerAccount.code.like("payout:holds:%"))
        .group_by(LedgerAccount.currency)
    )).all():
        out[ccy] = out.get(ccy, ZERO) + Decimal(amt)
    return {c: v for c, v in out.items() if v}


async def _snapshot_balance(db: AsyncSession, name_like: str, currency: str) -> Decimal | None:
    row = (await db.execute(
        select(CustodianBalanceSnapshot.balance)
        .join(Custodian, Custodian.id == CustodianBalanceSnapshot.custodian_id)
        .where(Custodian.name.ilike(name_like), CustodianBalanceSnapshot.currency == currency)
        .order_by(CustodianBalanceSnapshot.as_of.desc()).limit(1)
    )).scalar_one_or_none()
    return Decimal(row) if row is not None else None


async def _book(db: AsyncSession, name: str, currency: str) -> Decimal:
    return Decimal((await chart.sys_account(db, name, currency)).balance or 0)


async def snapshot(db: AsyncSession) -> Snapshot:
    s = get_settings()
    liabilities = await _liabilities(db)
    usd = liabilities.get("USD", ZERO)
    target = (usd * s.rain_collateral_target_pct / 100).quantize(MICRO, rounding=ROUND_UP)
    sources: dict[str, str] = {}
    rain = await _snapshot_balance(db, "%rain%", "USD")
    sources["rain"] = "provider" if rain is not None else "ledger"
    if rain is None:
        rain = await _book(db, "SYS_TREASURY_RAIN_USDC", "USD")
    yellowcard: dict[str, Decimal] = {}
    for ccy in sorted(set(liabilities) | {"USD"}):
        bal = await _snapshot_balance(db, "%yellow%card%", ccy)
        sources[f"yellowcard:{ccy}"] = "provider" if bal is not None else "ledger"
        yellowcard[ccy] = bal if bal is not None else await _book(db, "SYS_TREASURY_YELLOWCARD_FLOAT", ccy)
    bank: dict[str, Decimal] = {}
    for ccy in sorted(c for c in liabilities if c != "USD"):
        from app.integrations import access_bank

        bal = await access_bank.bank_balance(db, ccy)  # trust accounts' statements (Access Bank, Ecobank)
        sources[f"bank:{ccy}"] = "provider" if bal is not None else "ledger"
        bank[ccy] = bal if bal is not None else await _book(db, "SYS_TREASURY_LOCAL_BANK", ccy)
    source = "provider" if all(v == "provider" for v in sources.values()) else "ledger"
    return Snapshot(liabilities, usd, target, rain, yellowcard, source, sources, bank)


async def _alert(message: str, **details) -> None:
    log.warning("treasury_alert", message=message, **{k: str(v) for k, v in details.items()})


async def _send_usdc(amount: Decimal) -> str:
    """Instruct Yellow Card to send USDC to Rain's collateral address. Mock mode
    (development, tests) settles instantly; live use waits for Yellow Card's
    stablecoin-transfer API to be confirmed for our account."""
    from app.integrations import yellowcard as yc

    if yc.mode() == "mock":
        return f"MOCK-USDC-{uuid.uuid4().hex[:12].upper()}"
    raise ApiError("Yellow Card stablecoin transfer is not connected yet: send it from the Yellow Card portal",
                   status_code=503)


async def run(db: AsyncSession, *, trigger: str = "auto", actor_id=None) -> TreasuryRebalanceLog | None:
    """Check custody and top up Rain if needed. Returns the log row written
    (None for a quiet `ok` check already logged within the hour)."""
    s = get_settings()
    snap = await snapshot(db)
    gap, local_gaps = snap.usd_coverage_gap, snap.local_gaps()
    needs = snap.target_collateral > 0 and snap.ratio < s.rain_collateral_min_ratio
    if trigger == "manual":
        needs = snap.rain_balance < snap.target_collateral
    amount = max(ZERO, snap.target_collateral - snap.rain_balance) if needs else ZERO
    if amount > 0 and snap.yellowcard_usd < amount:
        amount = max(ZERO, snap.yellowcard_usd)  # send what custody has; the gap alert covers the rest

    log_row = TreasuryRebalanceLog(
        trigger=trigger, usd_liabilities=snap.usd_liabilities, target_collateral=snap.target_collateral,
        rain_balance=snap.rain_balance, yellowcard_usd_balance=snap.yellowcard_usd, collateral_ratio=snap.ratio,
        amount=amount, balance_source=snap.source, actor_id=actor_id, status="ok",
    )
    notes = []
    if gap > 0 or local_gaps:
        log_row.status = "alert"
        notes.append("Safeguarding shortfall: customer balances exceed custody "
                     + ", ".join([f"USD {gap}"] * (gap > 0) + [f"{c} {v}" for c, v in local_gaps.items()]))
        await _alert("custody_shortfall", usd_gap=gap, **{f"gap_{c}": v for c, v in local_gaps.items()})
    if amount > 0:
        address = s.rain_collateral_address
        if s.treasury_rebalance_mode == "auto" and address:
            try:
                ref = await _send_usdc(amount)
                log_row.provider_reference = ref
                await _book_transfer(db, amount, ref)
                log_row.status = "completed" if log_row.status != "alert" else "alert"
                log_row.completed_at = datetime.now(UTC)
                notes.append(f"Sent USDC {amount} to Rain ({ref})")
            except ApiError as e:
                log_row.status = "pending" if log_row.status != "alert" else "alert"
                notes.append(f"Send USDC {amount} to Rain manually: {e.message}")
        else:
            log_row.status = "pending" if log_row.status != "alert" else "alert"
            where = f"{address} ({s.rain_collateral_network})" if address else "Rain's collateral address (not set)"
            notes.append(f"Send USDC {amount} from Yellow Card custody to {where}, then mark completed")
        await _alert("rain_collateral_low", ratio=snap.ratio, target=snap.target_collateral,
                     rain=snap.rain_balance, amount=amount)
    elif needs and amount <= 0:
        log_row.status = "alert"
        notes.append("Rain collateral is low and Yellow Card USD custody is empty")
    log_row.note = "; ".join(notes) or None

    if log_row.status == "ok" and trigger == "auto":
        last = (await db.execute(select(TreasuryRebalanceLog.created_at)
                                 .order_by(TreasuryRebalanceLog.created_at.desc()).limit(1))).scalar_one_or_none()
        if last is not None and datetime.now(UTC) - last < QUIET:
            return None
    db.add(log_row)
    await db.flush()
    return log_row


async def _book_transfer(db: AsyncSession, amount: Decimal, reference: str) -> None:
    """USDC moved Yellow Card custody -> Rain collateral (both our assets)."""
    amt = posting.money(amount)
    await posting.post(
        db, kind="treasury_rebalance", description=f"USDC to Rain collateral ({reference})",
        legs=[posting.debit(await chart.sys_account(db, "SYS_TREASURY_RAIN_USDC", "USD"), amt),
              posting.credit(await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", "USD"), amt)],
        details={"reference": reference},
    )


async def complete(db: AsyncSession, log_id: str, *, reference: str, amount: Decimal | None = None) -> TreasuryRebalanceLog:
    """An admin confirms a USDC transfer sent by hand (with its reference)."""
    try:
        row = (await db.execute(select(TreasuryRebalanceLog).where(TreasuryRebalanceLog.id == uuid.UUID(log_id))
                                .with_for_update())).scalar_one_or_none()
    except ValueError:
        row = None
    if row is None:
        raise ApiError("Rebalance not found", status_code=404)
    if row.status not in ("pending", "alert") or row.completed_at is not None:
        raise ApiError("This rebalance is already closed", status_code=409)
    sent = posting.money(amount if amount is not None else row.amount)
    if sent <= 0:
        raise ApiError("Amount must be more than zero")
    await _book_transfer(db, sent, reference)
    row.amount, row.provider_reference = sent, reference[:120]
    row.status, row.completed_at = "completed", datetime.now(UTC)
    await db.flush()
    return row
