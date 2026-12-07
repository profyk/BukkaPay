"""aml_alerts_register: flagged transactions and activities, the compliance officer's decision, and filing with
the FIC (app.models.regulatory.AmlAlert).

Where alerts come from
* Cash at agents (app.agents.aml.monitor): every single cash transaction in excess of R49 999.99 is a CTR alert
  of its own (FICA s28, Guidance Note 5C: per transaction, the cash portion only; no aggregation). Cash that
  only crosses the threshold when added up, structuring and cash cycling are STR candidates (s29(1)(b)(iii)).
* Transaction monitoring (app.network.compliance._raise): every high-severity risk event.
* A compliance officer, by hand (any customer, transactions by reference).

Lifecycle: open → reviewing → ready (type, reason and action complete, goAML file generated) → filed (the FIC's
reference recorded; then frozen by the database) — or dismissed with a written reason (kept, never deleted).
Tipping-off (FICA s29(3)): nothing here is ever shown to the customer or to non-compliance staff.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.compliance.deadlines import due_for
from app.core.errors import ApiError
from app.models.regulatory import AmlAlert

TYPES = ("CTR", "STR", "SAR", "TPR")
CTR_THRESHOLD_ZAR = Decimal("49999.99")  # reportable: cash IN EXCESS of this (FICA s28, Guidance Note 5C)


def is_ctr_amount(amount: Decimal, currency: str) -> bool:
    return currency.upper() == "ZAR" and amount > CTR_THRESHOLD_ZAR


def _reference() -> str:
    return f"BKP-AML-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3).upper()}"


async def create(db: AsyncSession, *, source: str, report_type: str | None = None, rule: str | None = None,
                 user_id: uuid.UUID | None = None, merchant_id: uuid.UUID | None = None,
                 transactions: list[dict] | None = None, risk_event_id: uuid.UUID | None = None,
                 case_id: uuid.UUID | None = None, aware_at: datetime | None = None,
                 reason: str | None = None) -> AmlAlert:
    if report_type is not None and report_type not in TYPES:
        raise ApiError(f"Unknown report type {report_type}")
    txs = transactions or []
    aware = aware_at or datetime.now(UTC)
    amounts = [Decimal(str(t["amount"])) for t in txs if t.get("amount") is not None]
    currencies = {t.get("currency") for t in txs if t.get("currency")}
    alert = AmlAlert(reference=_reference(), report_type=report_type, source=source, rule=rule, user_id=user_id,
                     merchant_id=merchant_id, transactions=txs, risk_event_id=risk_event_id, case_id=case_id,
                     amount=sum(amounts, Decimal(0)) if amounts else None,
                     currency=currencies.pop() if len(currencies) == 1 else None,
                     aware_at=aware, due_at=due_for(report_type, aware), status="open", indicators=[],
                     reason=reason)
    db.add(alert)
    await db.flush()
    return alert


def agent_cash_tx(tx, agent=None) -> dict:
    """The transaction record an alert keeps for a cash transaction at an agent."""
    return {"kind": "agent_cash", "id": str(tx.id), "reference": tx.reference,
            "occurred_at": (tx.completed_at or tx.created_at or datetime.now(UTC)).isoformat(),
            "amount": str(tx.amount), "currency": tx.currency, "direction": "in" if tx.kind == "cash_in" else "out",
            "method": "cash", "agent_id": str(tx.agent_id) if tx.agent_id else None,
            "agent_name": getattr(agent, "display_name", None), "wallet_card_id": str(tx.wallet_card_id)}


async def resolve_references(db: AsyncSession, references: list[str]) -> list[dict]:
    """Transactions named by reference (cash at agents, transfers abroad, ledger entries) → alert records."""
    from app.models.ledger import JournalEntry
    from app.models.payouts import Payout, PayoutRecipient
    from app.models.revenue import AgentTransaction

    out: list[dict] = []
    for ref in [r.strip() for r in references if r and r.strip()][:50]:
        tx = (await db.execute(select(AgentTransaction).where(AgentTransaction.reference == ref))).scalar_one_or_none()
        if tx is not None:
            out.append(agent_cash_tx(tx))
            continue
        p = (await db.execute(select(Payout).where(Payout.reference == ref))).scalar_one_or_none()
        if p is not None:
            rec = await db.get(PayoutRecipient, p.recipient_id)
            out.append({"kind": "payout", "id": str(p.id), "reference": p.reference,
                        "occurred_at": (p.completed_at or p.created_at).isoformat(),
                        "amount": str(Decimal(p.send_amount) / 100), "currency": p.send_currency, "direction": "out",
                        "method": p.method, "country": p.country, "purpose": p.purpose,
                        "receive_amount": str(Decimal(p.receive_amount) / 100), "receive_currency": p.receive_currency,
                        "counterparty": {"first_name": rec.first_name, "last_name": rec.last_name,
                                         "bank_name": rec.bank_name, "account_number": rec.account_number,
                                         "msisdn": rec.msisdn, "country": rec.country} if rec else None})
            continue
        je = (await db.execute(select(JournalEntry).where(JournalEntry.reference == ref))).scalar_one_or_none()
        if je is not None:
            out.append({"kind": "journal", "id": str(je.id), "reference": je.reference,
                        "occurred_at": je.posted_at.isoformat(), "description": je.description,
                        "amount": (je.details or {}).get("amount"), "currency": (je.details or {}).get("currency"),
                        "method": je.kind})
            continue
        raise ApiError(f"No transaction found with reference {ref}", status_code=404)
    return out


async def get(db: AsyncSession, alert_id: str) -> AmlAlert:
    try:
        alert = await db.get(AmlAlert, uuid.UUID(alert_id), with_for_update=True)
    except ValueError:
        alert = None
    if alert is None:
        raise ApiError("Alert not found", status_code=404)
    return alert


def _editable(alert: AmlAlert) -> None:
    if alert.status in ("filed", "dismissed"):
        raise ApiError(f"This alert is {alert.status}", status_code=409)


async def update(db: AsyncSession, alert: AmlAlert, *, by: str, report_type: str | None = None,
                 reason: str | None = None, action: str | None = None, indicators: list[str] | None = None,
                 references: list[str] | None = None, assigned_to: str | None = None) -> AmlAlert:
    _editable(alert)
    if report_type is not None:
        if report_type not in TYPES:
            raise ApiError(f"Unknown report type {report_type}")
        if report_type == "CTR" and alert.transactions and not any(
                t.get("method") == "cash" and is_ctr_amount(Decimal(str(t.get("amount") or 0)), t.get("currency") or "")
                for t in alert.transactions):
            raise ApiError("A CTR needs a cash transaction in excess of R49 999.99 (FICA s28)")
        alert.report_type = report_type
        alert.due_at = due_for(report_type, alert.aware_at)
    if reason is not None:
        alert.reason = reason.strip()[:4000] or None
    if action is not None:
        alert.action = action.strip()[:4000] or None
    if indicators is not None:
        alert.indicators = sorted({i.strip()[:40] for i in indicators if i and i.strip()})
    if references is not None:
        alert.transactions = await resolve_references(db, references)
        amounts = [Decimal(str(t["amount"])) for t in alert.transactions if t.get("amount") is not None]
        alert.amount = sum(amounts, Decimal(0)) if amounts else None
    if assigned_to is not None:
        alert.assigned_to = assigned_to[:80] or None
    if alert.status == "open":
        alert.status = "reviewing"
    alert.xml_sha256 = None  # anything changed: the goAML file must be generated again
    alert.decided_by, alert.decided_at = by[:80], datetime.now(UTC)
    if alert.status == "ready":
        alert.status = "reviewing"
    await db.flush()
    return alert


async def dismiss(db: AsyncSession, alert: AmlAlert, *, by: str, reason: str) -> AmlAlert:
    _editable(alert)
    if len(reason.strip()) < 10:
        raise ApiError("Write down why this doesn't need reporting (it is kept for the FICA record)")
    alert.status, alert.dismissal_reason = "dismissed", reason.strip()[:4000]
    alert.decided_by, alert.decided_at = by[:80], datetime.now(UTC)
    await db.flush()
    return alert


async def mark_filed(db: AsyncSession, alert: AmlAlert, *, by: str, fic_reference: str,
                     via: str = "xml") -> AmlAlert:
    """`via`: "xml" (the generated file was uploaded) or "web_form" (typed into the goAML web form instead)."""
    if alert.status in ("filed", "dismissed"):
        raise ApiError(f"This alert is {alert.status}", status_code=409)
    if via == "xml" and (alert.status != "ready" or not alert.xml_sha256):
        raise ApiError("Generate the goAML file without errors first, then upload it to the FIC", status_code=409)
    if via == "web_form" and not (alert.report_type and (alert.reason or "").strip() and (alert.action or "").strip()):
        raise ApiError("Record the report type, reason and action that were reported", status_code=409)
    ref = fic_reference.strip()
    if len(ref) < 3:
        raise ApiError("Enter the reference the FIC's goAML portal gave the report")
    alert.status, alert.fic_reference = "filed", ref[:80]
    alert.filed_at, alert.filed_by = datetime.now(UTC), by[:80]
    await db.flush()
    return alert


async def listing(db: AsyncSession, *, status: str | None = None, report_type: str | None = None,
                  q: str | None = None, limit: int = 200) -> list[dict]:
    from app.models.user import User

    stmt = select(AmlAlert, User.name, User.email).outerjoin(User, User.id == AmlAlert.user_id)
    if status == "active":
        stmt = stmt.where(AmlAlert.status.in_(("open", "reviewing", "ready")))
    elif status:
        stmt = stmt.where(AmlAlert.status == status)
    if report_type:
        stmt = stmt.where(AmlAlert.report_type == report_type)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(AmlAlert.reference.ilike(like), AmlAlert.fic_reference.ilike(like),
                              User.email.ilike(like), User.name.ilike(like)))
    rows = (await db.execute(stmt.order_by(AmlAlert.due_at.asc().nulls_last(), AmlAlert.created_at.desc())
                             .limit(limit))).all()
    now = datetime.now(UTC)
    return [{**as_dict(a), "customerName": name, "customerEmail": email,
             "overdue": bool(a.due_at and a.due_at < now and a.status not in ("filed", "dismissed"))}
            for a, name, email in rows]


async def counts(db: AsyncSession) -> dict:
    rows = (await db.execute(select(AmlAlert.status, func.count()).group_by(AmlAlert.status))).all()
    return {s: n for s, n in rows}


def as_dict(a: AmlAlert) -> dict:
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {"id": str(a.id), "reference": a.reference, "reportType": a.report_type, "source": a.source,
            "rule": a.rule, "userId": str(a.user_id) if a.user_id else None,
            "merchantId": str(a.merchant_id) if a.merchant_id else None, "transactions": a.transactions,
            "amount": str(a.amount) if a.amount is not None else None, "currency": a.currency,
            "awareAt": iso(a.aware_at), "dueAt": iso(a.due_at), "status": a.status, "indicators": a.indicators,
            "reason": a.reason, "action": a.action, "assignedTo": a.assigned_to, "decidedBy": a.decided_by,
            "decidedAt": iso(a.decided_at), "dismissalReason": a.dismissal_reason, "xmlSha256": a.xml_sha256,
            "xmlGeneratedAt": iso(a.xml_generated_at), "ficReference": a.fic_reference, "filedAt": iso(a.filed_at),
            "filedBy": a.filed_by, "createdAt": iso(a.created_at), "caseId": str(a.case_id) if a.case_id else None}
