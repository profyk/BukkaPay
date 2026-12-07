"""Post-import customs document tracker for advance import payments (SARB import verification).

Daily (worker): every awaited bill of lading / airway bill / SARS SAD 500 gets reminders 30, 14, 7 and 1 day(s)
before it is due; once overdue the document and the trade payment are marked overdue, the customer is told, and an
aml_alerts entry ("customs_docs_overdue") puts it in front of the compliance officer.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.trade_compliance import TradeDocument, TradePayment

REMINDER_DAYS = (30, 14, 7, 1)


async def run(db: AsyncSession, *, now: datetime | None = None) -> dict:
    from app.compliance import alerts as aml_alerts
    from app.models.enums import NotificationType
    from app.services import notification_service

    now = now or datetime.now(UTC)
    done = {"reminders": 0, "overdue": 0}
    docs = (await db.execute(select(TradeDocument).where(TradeDocument.status == "awaiting",
                                                         TradeDocument.due_at.is_not(None))
                             .with_for_update(skip_locked=True).limit(1000))).scalars().all()
    for doc in docs:
        tp = await db.get(TradePayment, doc.trade_payment_id) if doc.trade_payment_id else None
        label = "bill of lading / airway bill" if doc.kind == "bill_of_lading" else "SARS SAD 500"
        ref = tp.reference if tp else "your import payment"
        assert doc.due_at is not None
        days_left = (doc.due_at - now).days
        if doc.due_at <= now:
            doc.status = "overdue"
            if tp is not None and tp.customs_status != "overdue":
                tp.customs_status = "overdue"
                await aml_alerts.create(db, source="rule", rule="customs_docs_overdue", user_id=tp.payer_user_id,
                                        merchant_id=tp.payer_merchant_id,
                                        transactions=[{"kind": "trade_payment", "reference": tp.reference,
                                                       "amount": str(tp.amount), "currency": tp.currency,
                                                       "occurred_at": (tp.executed_at or tp.created_at).isoformat(),
                                                       "method": "wallet", "direction": "out",
                                                       "country": (tp.corridor or "")[-2:]}],
                                        reason=None)
            await notification_service.create_notification(
                db, doc.user_id, NotificationType.ALERT, "Customs documents overdue",
                f"The {label} for {ref} was due on {doc.due_at:%d %b %Y}. Upload it now: your bank must verify the "
                "import (SARB rules) and further payments abroad may be held.")
            done["overdue"] += 1
            continue
        due_reminders = [d for d in REMINDER_DAYS if days_left <= d]
        if len(due_reminders) > doc.reminders_sent:
            doc.reminders_sent = len(due_reminders)
            await notification_service.create_notification(
                db, doc.user_id, NotificationType.INFO, "Customs documents due",
                f"Upload the {label} for {ref} by {doc.due_at:%d %b %Y} ({max(days_left, 0)} days left).")
            done["reminders"] += 1
    await db.commit()
    return done
