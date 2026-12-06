"""Anti-money-laundering controls for cash at agents (the highest-risk channel: physical cash).

Enforced BEFORE any money moves (the request is refused):
  * an agent can't serve its own owner or staff (same person, phone or ID number) — self-dealing
  * no cash for frozen accounts or anyone with an open high-priority compliance case
  * daily cash limits per customer by verification level (cash-in and cash-out counted separately);
    unverified customers can't use cash at all

Monitored AFTER the money moves (risk event + case for a compliance officer):
  * cash threshold report: each single cash transaction in excess of the FIC threshold (R49 999.99 in South
    Africa) is a CTR of its own (FICA s28, FIC Guidance Note 5C: per transaction, not aggregated) — an
    aml_alerts record, due within 3 days (app.compliance.alerts)
  * cash that only exceeds the threshold when the day's transactions are added up: a possible STR (structuring
    to avoid a report, s29(1)(b)(iii); GN 5C §23–24)
  * cash structuring: three or more cash transactions in 24 hours each just under the threshold
  * cash cycling: cash deposited and taken out again within 24 hours
  * agent concentration: one agent serving the same customer many times in a day

Limits and thresholds are policy (Admin → Revenue & pricing → Policy → agents).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.merchant import Merchant
from app.models.platform import ComplianceCase
from app.models.revenue import Agent, AgentTransaction
from app.models.user import User

DAY = timedelta(hours=24)
# Cash threshold per currency: reportable when a transaction is IN EXCESS of it (South Africa: FICA s28).
CASH_THRESHOLD = {"ZAR": Decimal("49999.99"), "BWP": Decimal("10000.00"), "USD": Decimal("3000.00")}
STRUCTURING_BAND = Decimal("0.70")
STRUCTURING_COUNT = 3
CYCLE_MIN = {"ZAR": Decimal("5000"), "BWP": Decimal("1000"), "USD": Decimal("300")}
SAME_CUSTOMER_PER_AGENT = 5

DEFAULT_LIMITS = {"cash_daily_limit_kyc1": 3000, "cash_daily_limit_kyc2": 25000, "cash_daily_limit_kyc3": 50000}


def _digits(v: str | None) -> str:
    return "".join(ch for ch in (v or "") if ch.isdigit())


async def _cash_24h(db: AsyncSession, user_id, kind: str) -> tuple[Decimal, int]:
    row = (await db.execute(select(func.coalesce(func.sum(AgentTransaction.amount), 0), func.count())
                            .where(AgentTransaction.user_id == user_id, AgentTransaction.kind == kind,
                                   AgentTransaction.status.in_(("completed", "pending")),
                                   AgentTransaction.created_at >= datetime.now(UTC) - DAY))).one()
    return Decimal(row[0]), int(row[1])


async def self_dealing(db: AsyncSession, agent: Agent, customer: User) -> None:
    """An agent may not move cash for its own owner (same account, phone or ID document)."""
    owner = await db.get(User, (await db.get(Merchant, agent.merchant_id)).user_id)
    same = owner is not None and (
        owner.id == customer.id
        or (len(_digits(owner.phone)) >= 9 and _digits(owner.phone)[-9:] == _digits(customer.phone)[-9:])
        or (owner.kyc_document_number and owner.kyc_document_number == customer.kyc_document_number))
    if same:
        raise ApiError("Agents can't serve their own accounts. Ask another agent.", status_code=403)


async def preflight(db: AsyncSession, *, customer: User, amount: Decimal, kind: str, currency: str,
                    agent: Agent | None = None, policy: dict | None = None) -> None:
    """Refuse the cash transaction if it breaks an AML rule (nothing has moved yet)."""
    if customer.frozen or customer.deleted_at is not None:
        raise ApiError("This account can't use cash services", status_code=403)
    open_case = (await db.execute(select(func.count()).select_from(ComplianceCase).where(
        ComplianceCase.user_id == customer.id, ComplianceCase.status.in_(("open", "investigating")),
        ComplianceCase.priority == "high"))).scalar_one()
    if open_case:
        raise ApiError("Cash services are paused on this account while a review is completed. Contact support.",
                       status_code=403)
    level = customer.kyc_level or 0
    if level < 1:
        raise ApiError("Verify your identity to use cash at agents", status_code=403)
    if agent is not None:
        await self_dealing(db, agent, customer)
    limits = {**DEFAULT_LIMITS, **(policy or {})}
    cap = Decimal(str(limits[f"cash_daily_limit_kyc{min(level, 3)}"]))
    used, _ = await _cash_24h(db, customer.id, kind)
    if used + amount > cap:
        left = max(Decimal(0), cap - used)
        raise ApiError(f"Daily cash limit reached for your verification level: {currency} {left:.2f} left today. "
                       "Complete full verification to raise it.", status_code=409)


async def monitor(db: AsyncSession, *, customer: User, agent: Agent, amount: Decimal, kind: str, currency: str,
                  reference: str) -> None:
    """After the money moved: raise risk events / CTR cases (same transaction)."""
    from app.compliance import alerts as aml_alerts
    from app.network.compliance import _raise

    threshold = CASH_THRESHOLD.get(currency, Decimal("3000"))
    total, count = await _cash_24h(db, customer.id, kind)
    details = {"currency": currency, "kind": kind, "amount": str(amount), "agent_id": str(agent.id),
               "total_24h": str(total), "count_24h": count}
    if amount > threshold:
        # A CTR for this transaction (never skipped as a repeat: every qualifying transaction is reported).
        event = await _raise(db, customer.id, f"cash_threshold_report_{kind}", "high", 90, reference,
                             {**details, "threshold": str(threshold),
                              "action": "File a cash threshold report (CTR) with the FIC within 3 days"},
                             merchant_id=agent.merchant_id, alert=False)
        if aml_alerts.is_ctr_amount(amount, currency):
            tx = (await db.execute(select(AgentTransaction).where(AgentTransaction.reference == reference))
                  ).scalar_one_or_none()
            await aml_alerts.create(db, source="rule", report_type="CTR", rule=f"cash_threshold_report_{kind}",
                                    user_id=customer.id, merchant_id=agent.merchant_id,
                                    transactions=[aml_alerts.agent_cash_tx(tx, agent)] if tx else [],
                                    risk_event_id=event.id if event else None,
                                    case_id=event.case_id if event else None)
    elif total > threshold:
        await _raise(db, customer.id, f"cash_aggregate_over_threshold_{kind}", "high", 85, reference,
                     {**details, "threshold": str(threshold),
                      "action": "No CTR (no single transaction exceeds the threshold): consider an STR for "
                                "structuring (FICA s29(1)(b)(iii))"}, merchant_id=agent.merchant_id)
    near = (await db.execute(select(func.count()).select_from(AgentTransaction).where(
        AgentTransaction.user_id == customer.id, AgentTransaction.kind == kind,
        AgentTransaction.status.in_(("completed", "pending")),
        AgentTransaction.created_at >= datetime.now(UTC) - DAY,
        AgentTransaction.amount >= threshold * STRUCTURING_BAND, AgentTransaction.amount < threshold))).scalar_one()
    if near >= STRUCTURING_COUNT:
        await _raise(db, customer.id, "cash_structuring", "high", 90, reference,
                     {**details, "near_threshold_24h": near}, merchant_id=agent.merchant_id)
    if kind == "cash_out":
        cash_in, _ = await _cash_24h(db, customer.id, "cash_in")
        if cash_in >= CYCLE_MIN.get(currency, Decimal("300")) and total >= cash_in * Decimal("0.8"):
            await _raise(db, customer.id, "cash_in_out_cycle", "high", 80, reference,
                         {**details, "cash_in_24h": str(cash_in)}, merchant_id=agent.merchant_id)
    same = (await db.execute(select(func.count()).select_from(AgentTransaction).where(
        AgentTransaction.agent_id == agent.id, AgentTransaction.user_id == customer.id,
        AgentTransaction.status == "completed", AgentTransaction.created_at >= datetime.now(UTC) - DAY))).scalar_one()
    if same >= SAME_CUSTOMER_PER_AGENT:
        await _raise(db, customer.id, "agent_customer_concentration", "medium", 55, reference,
                     {**details, "same_agent_24h": same}, merchant_id=agent.merchant_id)
