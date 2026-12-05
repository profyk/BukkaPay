"""Cash agent network: cash in and cash out at local shops. No bank, no
payment partner: it all moves on BukkaPay's ledger.

An agent is a verified (KYB-approved) merchant. Its e-money float is its
merchant balance in the local currency.

Cash-in (customer hands the agent cash):
    agent merchant account(C) → customer wallet(C)              amount
    commission expense(C)     → agent merchant account(C)       commission (we pay it)
  The agent needs enough float; the customer pays nothing.

Cash-out (customer wants cash):
  1. In the app, the customer asks for an amount and gets a one-time code
     (valid 30 min). Funds are held:
       customer wallet(C) → agent:cashout_hold(C)               amount + fee
  2. At any agent in that currency, the agent enters the code, hands over
     the cash, and is credited:
       agent:cashout_hold(C) → agent merchant account(C)        amount + agent share of the fee
                             → fee revenue(C)                    our share of the fee
  Unused codes expire and the hold returns to the wallet automatically.

Codes are stored only as a keyed hash, are single use, and an agent that
enters too many wrong codes is locked out for a while.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import aml
from app.core import crypto
from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, funds, posting
from app.models.enums import NotificationType, TransactionType
from app.models.merchant import Merchant
from app.models.revenue import Agent, AgentTransaction
from app.models.user import User
from app.models.wallet import Transaction, WalletCard
from app.network import compliance, fees, limits
from app.pricing.service import get_setting
from app.services import notification_service

CENT = Decimal("0.01")


def _hash(code: str) -> str:
    return crypto.sign(f"agent-cashout:{code}")


def _ref(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(5).upper()}"


async def _hold_account(db, currency: str):
    return await chart.sys_account(db, "SYS_AGENT_CASHOUT_HOLD", currency)


async def _commission_expense(db, currency: str):
    return await chart.sys_account(db, "SYS_EXPENSE_AGENT_COMMISSION", currency)


# ─── agents ─────────────────────────────────────────────────────────────────


# Only registered businesses may be cash agents (they handle other people's cash: AML and FIC duties).
AGENT_TYPES = {
    "sme": "Registered SME", "business": "Registered business / retail chain", "supermarket": "Supermarket",
    "money_market": "Money market / money-transfer counter",
}


async def apply(db: AsyncSession, merchant: Merchant, *, display_name: str, address: str, city: str | None,
                phone: str | None, opening_hours: str | None, latitude=None, longitude=None,
                agent_type: str | None = None) -> Agent:
    # Registered businesses only (SMEs, businesses, supermarkets, money markets): full business verification
    # with a registration certificate. They can apply while it's under review; an admin activates them once approved.
    if merchant.verification_tier == "individual" or merchant.kyb_status not in ("approved", "pending"):
        raise ApiError("Cash agents must be registered businesses (SMEs, businesses, supermarkets, money markets). "
                       "Complete business verification with your company registration first.", status_code=403)
    existing = (await db.execute(select(Agent).where(Agent.merchant_id == merchant.id))).scalar_one_or_none()
    agent = existing or Agent(merchant_id=merchant.id, status="pending")
    agent_type = (agent_type or "sme").strip().lower()
    if agent_type not in AGENT_TYPES:
        raise ApiError("Choose what kind of agent you are: " + ", ".join(AGENT_TYPES.values()))
    agent.agent_type = agent_type
    agent.display_name = display_name.strip()[:80]
    agent.address = address.strip()[:300]
    agent.city = (city or "").strip()[:60] or None
    agent.phone = (phone or "").strip()[:20] or None
    agent.opening_hours = (opening_hours or "").strip()[:80] or None
    agent.country = merchant.country_code
    agent.currency = merchant.settlement_currency
    agent.latitude = Decimal(str(latitude)) if latitude is not None else None
    agent.longitude = Decimal(str(longitude)) if longitude is not None else None
    if existing is None:
        db.add(agent)
    await db.flush()
    return agent


async def set_status(db: AsyncSession, agent: Agent, status: str, *, actor: str) -> Agent:
    if status not in ("active", "suspended", "pending"):
        raise ApiError("status must be active, suspended or pending")
    if status == "active":
        merchant = await db.get(Merchant, agent.merchant_id)
        if merchant is None or merchant.kyb_status != "approved" or merchant.verification_tier == "individual":
            raise ApiError("Only a registered business with approved business verification can be activated",
                           status_code=409)
    agent.status = status
    if status == "active":
        agent.approved_at, agent.approved_by = datetime.now(UTC), actor
    await db.flush()
    return agent


async def agent_for_merchant(db: AsyncSession, merchant: Merchant, *, require_active: bool = True) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.merchant_id == merchant.id))).scalar_one_or_none()
    if agent is None:
        raise ApiError("This business isn't a BukkaPay cash agent yet", status_code=404)
    if require_active and agent.status != "active":
        raise ApiError("Your cash agent account isn't active", status_code=403)
    return agent


async def volume_today(db, agent: Agent) -> Decimal:
    since = datetime.now(UTC) - timedelta(days=1)
    return Decimal((await db.execute(select(func.coalesce(func.sum(AgentTransaction.amount), 0)).where(
        AgentTransaction.agent_id == agent.id, AgentTransaction.status == "completed",
        AgentTransaction.completed_at >= since))).scalar_one())


async def nearby(db: AsyncSession, *, country: str | None, city: str | None) -> list[Agent]:
    q = select(Agent).where(Agent.status == "active").order_by(Agent.city, Agent.display_name).limit(100)
    if country:
        q = q.where(Agent.country == country.upper())
    if city:
        q = q.where(func.lower(Agent.city) == city.strip().lower())
    return list((await db.execute(q)).scalars())


# ─── cash-in ────────────────────────────────────────────────────────────────


async def quote_cash_in(db: AsyncSession, agent: Agent, customer: User | None, amount: Decimal, *,
                        policy: dict | None = None) -> dict:
    """The customer hands over amount + fee in cash; the agent keeps its share of the fee."""
    policy = policy or await get_setting(db, "agents")
    country = customer.residence_country if customer else agent.country
    fee = (await fees.compute(db, "cash_in", amount, currency=agent.currency, country=country)).fee
    agent_earns = (fee * Decimal(policy["cash_in_agent_share_pct"]) / 100).quantize(CENT, ROUND_HALF_UP)
    return {"fee": fee, "agent_earns": agent_earns, "ours": fee - agent_earns, "customer_pays": amount + fee,
            "float_needed": amount + fee - agent_earns}


async def earnings(db: AsyncSession, agent: Agent, *, since: datetime) -> dict:
    rows = (await db.execute(select(AgentTransaction.kind, func.count(), func.coalesce(func.sum(AgentTransaction.commission), 0),
                                    func.coalesce(func.sum(AgentTransaction.amount), 0))
                             .where(AgentTransaction.agent_id == agent.id, AgentTransaction.status == "completed",
                                    AgentTransaction.completed_at >= since).group_by(AgentTransaction.kind))).all()
    out = {"cash_in": {"count": 0, "earned": Decimal(0), "volume": Decimal(0)},
           "cash_out": {"count": 0, "earned": Decimal(0), "volume": Decimal(0)}}
    for kind, n, earned, vol in rows:
        out[kind] = {"count": n, "earned": Decimal(earned), "volume": Decimal(vol)}
    return out


async def cash_in(db: AsyncSession, agent: Agent, *, customer: User, amount: Decimal, served_by) -> AgentTransaction:
    if amount <= 0:
        raise ApiError("Enter an amount")
    if customer.frozen or customer.deleted_at is not None:
        raise ApiError("This customer's account can't receive money", status_code=403)
    from app.services.wallet_service import get_or_create_currency_card

    wallet = await get_or_create_currency_card(db, customer.id, agent.currency)
    await aml.preflight(db, customer=customer, amount=amount, kind="cash_in", currency=agent.currency, agent=agent,
                        policy=await get_setting(db, "agents"))
    await limits.check(db, customer, "funding", amount, currency=agent.currency, country=customer.residence_country)
    if await volume_today(db, agent) + amount > agent.daily_limit:
        raise ApiError("This agent has reached today's limit", status_code=409)
    policy = await get_setting(db, "agents")
    q = await quote_cash_in(db, agent, customer, amount, policy=policy)
    bonus = (amount * Decimal(policy.get("cash_in_commission_bps", 0)) / Decimal(10_000)).quantize(CENT, ROUND_HALF_UP)
    commission = q["agent_earns"] + bonus
    merchant = await db.get(Merchant, agent.merchant_id)
    agent_acct = await ledger_accounts.merchant_account(db, merchant, agent.currency)
    # The agent takes amount + fee in cash; their float pays the customer's wallet the amount, plus our half
    # of the fee (they keep their half in cash).
    legs = [posting.debit(agent_acct, amount + q["ours"]),
            posting.credit(await ledger_accounts.wallet_account(db, wallet), amount)]
    if q["ours"] > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_AGENT_FEES", agent.currency), q["ours"]))
    if bonus > 0:
        legs += [posting.debit(await _commission_expense(db, agent.currency), bonus), posting.credit(agent_acct, bonus)]
    try:
        entry = await posting.post(db, kind="agent_cash_in", description=f"Cash-in at {agent.display_name}", legs=legs,
                                   details={"agent_id": str(agent.id), "customer_id": str(customer.id)})
    except posting.InsufficientFunds as e:
        raise ApiError("Your agent float is too low for this cash-in. Top up your BukkaPay business balance first.",
                       status_code=402) from e
    tx = AgentTransaction(reference=_ref("CI"), kind="cash_in", status="completed", agent_id=agent.id, user_id=customer.id,
                          wallet_card_id=wallet.id, currency=agent.currency, amount=amount, fee=q["fee"],
                          commission=commission, journal_entry_id=entry.id, served_by=served_by,
                          completed_at=datetime.now(UTC), details={})
    db.add(tx)
    db.add(Transaction(user_id=customer.id, card_id=wallet.id, title=f"Cash deposit at {agent.display_name}",
                       category="topup", amount=amount, type=TransactionType.CREDIT, icon="cash"))
    await notification_service.create_notification(
        db, customer.id, NotificationType.SUCCESS, "Cash deposited",
        f"{agent.currency} {amount:.2f} added to your wallet at {agent.display_name}"
        + (f" (agent fee {agent.currency} {q['fee']:.2f} paid in cash)" if q["fee"] else "") + f". Ref {tx.reference}.",
        related_type="transfer",
    )
    await aml.monitor(db, customer=customer, agent=agent, amount=amount, kind="cash_in", currency=agent.currency,
                      reference=tx.reference)
    await compliance.evaluate(db, user=customer, amount=amount, currency=agent.currency, kind="agent_cash_in",
                              reference=tx.reference)
    await db.flush()
    return tx


# ─── cash-out ───────────────────────────────────────────────────────────────


async def _cash_currency_check(db: AsyncSession, user: User, wallet: WalletCard) -> None:
    """Agents hand out local cash: a code must be in a currency an active agent in the country pays out,
    otherwise no one could ever redeem it (USD codes in South Africa, for example)."""
    from sqlalchemy import select

    paid_out = set((await db.execute(select(Agent.currency).where(
        Agent.status == "active", Agent.country == (user.residence_country or "").upper()))).scalars())
    if paid_out and wallet.currency not in paid_out:
        cash = ", ".join(sorted(paid_out))
        raise ApiError(f"Agents near you pay out {cash} cash. Move money from your {wallet.currency} wallet to your "
                       f"{cash} wallet first, then withdraw.", status_code=409)


async def quote_cash_out(db: AsyncSession, user: User, wallet: WalletCard, amount: Decimal) -> Decimal:
    await _cash_currency_check(db, user, wallet)
    return (await fees.compute(db, "cash_out", amount, currency=wallet.currency, country=user.residence_country)).fee


async def request_cash_out(db: AsyncSession, user: User, wallet: WalletCard, amount: Decimal) -> tuple[AgentTransaction, str]:
    await _cash_currency_check(db, user, wallet)
    """Returns the transaction and the one-time code (shown once, never stored)."""
    if amount <= 0:
        raise ApiError("Enter an amount")
    if (user.kyc_level or 0) < 1:
        raise ApiError("Verify your identity to withdraw cash", status_code=403)
    await aml.preflight(db, customer=user, amount=amount, kind="cash_out", currency=wallet.currency,
                        policy=await get_setting(db, "agents"))
    await limits.check(db, user, "withdrawal", amount, currency=wallet.currency, country=user.residence_country)
    fee = await quote_cash_out(db, user, wallet, amount)
    await funds.require(db, wallet, amount + fee, what="withdraw cash", outbound=True)
    policy = await get_setting(db, "agents")
    entry = await posting.post(
        db, kind="agent_cash_out_hold", description="Cash-out code issued",
        legs=[posting.debit(await ledger_accounts.wallet_account(db, wallet), amount + fee),
              posting.credit(await _hold_account(db, wallet.currency), amount + fee)],
        details={"user_id": str(user.id)},
    )
    while True:  # 8 digits; retry on the (tiny) chance of a live collision
        code = f"{secrets.randbelow(10**8):08d}"
        clash = (await db.execute(select(AgentTransaction.id).where(AgentTransaction.code_hash == _hash(code)))).first()
        if not clash:
            break
    tx = AgentTransaction(reference=_ref("CO"), kind="cash_out", status="pending", user_id=user.id, wallet_card_id=wallet.id,
                          currency=wallet.currency, amount=amount, fee=fee, code_hash=_hash(code), hold_entry_id=entry.id,
                          expires_at=datetime.now(UTC) + timedelta(minutes=policy["code_ttl_minutes"]),
                          details={"attempts": 0})
    db.add(tx)
    db.add(Transaction(user_id=user.id, card_id=wallet.id, title="Cash withdrawal (code issued)", category="withdrawal",
                       amount=amount + fee, type=TransactionType.DEBIT, icon="cash", fee_amount=fee or None))
    await db.flush()
    return tx, code


LOCKOUT_SECONDS = 15 * 60


async def _wrong_code(agent: Agent) -> None:
    """Counts wrong codes per agent; past the limit the agent is locked out
    for LOCKOUT_SECONDS (8-digit codes can't be guessed in a few tries)."""
    from app.core.redis import get_redis

    redis = get_redis()
    key = f"agent:wrong_codes:{agent.id}"
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, LOCKOUT_SECONDS)


async def _locked_out(agent: Agent, max_attempts: int) -> bool:
    from app.core.redis import get_redis

    count = await get_redis().get(f"agent:wrong_codes:{agent.id}")
    return int(count or 0) >= max_attempts


async def complete_cash_out(db: AsyncSession, agent: Agent, *, code: str, served_by) -> AgentTransaction:
    policy = await get_setting(db, "agents")
    if await _locked_out(agent, policy["max_code_attempts"]):
        raise ApiError("Too many wrong codes. Try again in 15 minutes.", status_code=429)
    code = "".join(c for c in (code or "") if c.isdigit())
    tx = (await db.execute(select(AgentTransaction).where(AgentTransaction.code_hash == _hash(code))
                           .with_for_update())).scalar_one_or_none() if len(code) == 8 else None
    if tx is None or tx.kind != "cash_out":
        await _wrong_code(agent)
        raise ApiError("That code isn't valid. Check it with the customer.", status_code=404)
    if tx.status != "pending":
        raise ApiError("This code has already been used or cancelled", status_code=409)
    if tx.expires_at and tx.expires_at < datetime.now(UTC):
        # (the expiry job returns the money; this request changes nothing)
        raise ApiError("This code has expired. The customer's money goes back to their wallet.", status_code=410)
    if tx.currency != agent.currency:
        raise ApiError(f"This withdrawal is in {tx.currency}; you can only pay out {agent.currency}", status_code=409)
    if await volume_today(db, agent) + tx.amount > agent.daily_limit:
        raise ApiError("You've reached today's cash-out limit", status_code=409)
    await aml.self_dealing(db, agent, await db.get(User, tx.user_id))  # before any money moves
    agent_share = (tx.fee * Decimal(policy["cash_out_agent_share_pct"]) / 100).quantize(CENT, ROUND_HALF_UP)
    ours = tx.fee - agent_share
    merchant = await db.get(Merchant, agent.merchant_id)
    legs = [posting.debit(await _hold_account(db, tx.currency), tx.amount + tx.fee),
            posting.credit(await ledger_accounts.merchant_account(db, merchant, tx.currency), tx.amount + agent_share)]
    if ours > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_AGENT_FEES", tx.currency), ours))
    entry = await posting.post(db, kind="agent_cash_out", description=f"Cash-out at {agent.display_name}", legs=legs,
                               details={"agent_id": str(agent.id), "reference": tx.reference})
    tx.status, tx.agent_id, tx.commission, tx.journal_entry_id = "completed", agent.id, agent_share, entry.id
    tx.served_by, tx.completed_at = served_by, datetime.now(UTC)
    tx.code_hash = None  # single use: the code can never match again
    await notification_service.create_notification(
        db, tx.user_id, NotificationType.SUCCESS, "Cash collected",
        f"You collected {tx.currency} {tx.amount:.2f} at {agent.display_name}. Ref {tx.reference}.",
        related_type="transfer",
    )
    customer = await db.get(User, tx.user_id)
    await aml.monitor(db, customer=customer, agent=agent, amount=tx.amount, kind="cash_out", currency=tx.currency,
                      reference=tx.reference)
    await compliance.evaluate(db, user=customer, amount=tx.amount, currency=tx.currency, kind="agent_cash_out",
                              reference=tx.reference)
    await db.flush()
    return tx


async def cancel_cash_out(db: AsyncSession, user: User, tx_id: str) -> AgentTransaction:
    try:
        tid = uuid.UUID(tx_id)
    except ValueError as e:
        raise ApiError("Not found", status_code=404) from e
    tx = (await db.execute(select(AgentTransaction).where(AgentTransaction.id == tid, AgentTransaction.user_id == user.id)
                           .with_for_update())).scalar_one_or_none()
    if tx is None:
        raise ApiError("Not found", status_code=404)
    if tx.status == "pending":
        await _release(db, tx, "cancelled")
    return tx


async def _release(db: AsyncSession, tx: AgentTransaction, status: str) -> None:
    from app.models.ledger import JournalEntry

    hold = await db.get(JournalEntry, tx.hold_entry_id)
    await posting.reverse(db, hold, description=f"Cash-out {tx.reference} {status}: refunded")
    tx.status, tx.code_hash = status, None
    db.add(Transaction(user_id=tx.user_id, card_id=tx.wallet_card_id, title="Cash withdrawal refunded",
                       category="refund", amount=tx.amount + tx.fee, type=TransactionType.CREDIT, icon="refresh-cw"))
    await db.flush()


async def expire_codes(db: AsyncSession, *, limit: int = 500) -> int:
    rows = (await db.execute(select(AgentTransaction).where(AgentTransaction.status == "pending",
                                                            AgentTransaction.expires_at < datetime.now(UTC))
                             .limit(limit).with_for_update(skip_locked=True))).scalars().all()
    for tx in rows:
        await _release(db, tx, "expired")
    return len(rows)
