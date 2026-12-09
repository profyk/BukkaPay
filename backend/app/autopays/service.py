"""Autopays: scheduled payments a customer sets up once, with their PIN.

    payee       wallet   — a BukkaPay customer (same-currency send, like Send money)
                merchant — a BukkaPay business (like Scan & pay), paid from the chosen wallet
                reminder — a bill paid outside BukkaPay: we only remind (what autopays were before 0082)
    schedule    start_date + n × frequency (weekly / monthly / yearly; 31 Jan → 28 Feb → 31 Mar), until end_date or
                max_payments, whichever comes first
    runs        one auto_pay_runs row per due date (unique), so a due date is paid at most once even if the worker
                runs twice or two workers race; the autopay row is locked while it's processed
    failure     not enough money → retried after 6 h and again after 18 h, then the autopay is paused and the customer
                told; any other refusal (frozen wallet, business not accepting payments…) pauses it at once
    reminders   `remind_days_before` days before each due date (default 1): "R250 to Sipho tomorrow — top up if needed"

Money moves through the same services as the manual flows (wallet_service.send_money, merchant_service.merchant_pay),
so fees, limits, ledger postings and AML monitoring all apply unchanged.
"""
from __future__ import annotations

import calendar
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import posting
from app.models.enums import AutoPayFrequency, NotificationType
from app.models.loyalty import AutoPay, AutoPayRun
from app.models.merchant import Merchant
from app.models.user import User
from app.models.wallet import WalletCard

RETRY_DELAYS = (timedelta(hours=6), timedelta(hours=18))  # 3 attempts in all
RUN_HOUR_UTC = 6  # 08:00 in Johannesburg
MAX_PER_TICK = 200


def add_period(start: date, frequency: str, n: int) -> date:
    if frequency == AutoPayFrequency.WEEKLY:
        return start + timedelta(weeks=n)
    months = n * (12 if frequency == AutoPayFrequency.YEARLY else 1)
    y, m = divmod(start.month - 1 + months, 12)
    year, month = start.year + y, m + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def due_date(a: AutoPay) -> date | None:
    if a.start_date is None:
        return None
    return add_period(a.start_date, str(a.frequency.value if hasattr(a.frequency, "value") else a.frequency),
                      a.periods_elapsed or 0)


def _at(d: date) -> datetime:
    return datetime.combine(d, time(RUN_HOUR_UTC), tzinfo=UTC)


def _money(a: AutoPay) -> str:
    return f"{a.currency or ''} {a.amount:,.2f}".strip()


async def _notify(db: AsyncSession, user_id, title: str, message: str, kind=NotificationType.INFO, related=None) -> None:
    from app.services.notification_service import create_notification

    await create_notification(db, user_id, kind, title, message, related_id=str(related) if related else None,
                              related_type="autopay")


def _finished(a: AutoPay) -> bool:
    nxt = due_date(a)
    return (a.max_payments is not None and (a.payments_made or 0) >= a.max_payments) or \
        (a.end_date is not None and nxt is not None and nxt > a.end_date)


def _schedule(a: AutoPay) -> None:
    if _finished(a):
        a.status, a.is_active, a.next_payment_date = "ended", False, None
        return
    d = due_date(a)
    a.next_payment_date = _at(d) if d else None


# ─── setup & changes (the customer) ─────────────────────────────────────────


async def _source(db: AsyncSession, user_id: uuid.UUID, card_id) -> WalletCard:
    try:
        card = await db.get(WalletCard, uuid.UUID(str(card_id)))
    except ValueError:
        card = None
    if card is None or card.user_id != user_id:
        raise ApiError("Choose one of your wallets to pay from", status_code=404)
    if card.frozen or card.blocked:
        raise ApiError("That wallet is restricted", status_code=403)
    return card


async def _payee(db: AsyncSession, payer: User, payee: dict, card: WalletCard) -> tuple[str, uuid.UUID | None,
                                                                                         uuid.UUID | None, str]:
    kind = (payee or {}).get("type")
    if kind == "wallet":
        from app.services.wallet_service import _resolve_user

        to = await _resolve_user(db, str(payee.get("to") or "").strip(), country=payer.residence_country)
        if to is None:
            raise ApiError("Recipient not found. Check the @username, phone number or wallet ID.", status_code=404)
        if to.id == payer.id:
            raise ApiError("You can't set up an autopay to yourself — use Move between my wallets")
        return "wallet", to.id, None, to.name or to.wallet_id
    if kind == "merchant":
        try:
            m = await db.get(Merchant, uuid.UUID(str(payee.get("merchantId"))))
        except ValueError:
            m = None
        if m is None:
            raise ApiError("Business not found", status_code=404)
        from app.services.merchant_service import require_can_transact

        require_can_transact(m)
        if m.settlement_currency != card.currency:
            raise ApiError(f"{m.business_name} is paid in {m.settlement_currency}; choose a {m.settlement_currency} wallet")
        return "merchant", None, m.id, m.business_name
    raise ApiError("payee.type is wallet or merchant (or omit the payee for a reminder)")


async def create(db: AsyncSession, payer: User, body: dict) -> AutoPay:
    """PIN already verified by the route: that's the customer's consent to future payments."""
    frequency = body.get("frequency")
    if frequency not in [f.value for f in AutoPayFrequency]:
        raise ApiError("frequency is weekly, monthly or yearly")
    amount = posting.parse_amount(str(body.get("amount") or ""))
    name = str(body.get("billName") or "").strip()[:120]
    if not name:
        raise ApiError("Give it a name, e.g. Rent or School fees")
    today = datetime.now(UTC).date()
    start = _date(body.get("startDate") or body.get("nextPaymentDate")) or today  # older apps send nextPaymentDate
    if start < today:
        raise ApiError("The first payment can't be in the past")
    end = _date(body.get("endDate"))
    if end is not None and end < start:
        raise ApiError("The end date must be after the first payment")
    max_payments = _positive_int(body.get("maxPayments"), "maxPayments")
    remind = _remind(body.get("remindDaysBefore", 1))
    a = AutoPay(user_id=payer.id, bill_name=name, amount=amount, frequency=AutoPayFrequency(frequency),
                start_date=start, end_date=end, max_payments=max_payments, remind_days_before=remind,
                status="active", is_active=True, payments_made=0, periods_elapsed=0)
    if body.get("payee"):
        card = await _source(db, payer.id, body.get("fromCardId"))
        a.payee_type, a.payee_user_id, a.payee_merchant_id, a.payee_label = await _payee(db, payer, body["payee"], card)
        a.source_card_id, a.currency, a.consent_at = card.id, card.currency, datetime.now(UTC)
    else:
        a.payee_type, a.payee_label = "reminder", (str(body.get("payeeLabel") or "").strip()[:120] or None)
        a.currency = (str(body.get("currency") or "").upper()[:3] or None)
    _schedule(a)
    db.add(a)
    await db.flush()
    if a.payee_type != "reminder":
        await _notify(db, payer.id, "Autopay set up",
                      f"{_money(a)} to {a.payee_label} {frequency}, first on {start:%d %b %Y}. You can pause, skip or "
                      "cancel it any time.", NotificationType.SUCCESS, a.id)
    return a


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v if not isinstance(v, datetime) else v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise ApiError("Dates look like 2026-12-31") from None


def _positive_int(v, field: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a whole number") from None
    if n < 1 or n > 1000:
        raise ApiError(f"{field} must be between 1 and 1000")
    return n


def _remind(v) -> int:
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError("remindDaysBefore must be 0 to 14") from None
    if not 0 <= n <= 14:
        raise ApiError("remindDaysBefore must be 0 to 14")
    return n


async def get_own(db: AsyncSession, user_id: uuid.UUID, autopay_id: str, *, lock: bool = False) -> AutoPay:
    try:
        stmt = select(AutoPay).where(AutoPay.id == uuid.UUID(str(autopay_id)))
    except ValueError:
        raise ApiError("Autopay not found", status_code=404) from None
    if lock:
        stmt = stmt.with_for_update()
    a = (await db.execute(stmt)).scalar_one_or_none()
    if a is None or a.user_id != user_id:
        raise ApiError("Autopay not found", status_code=404)
    return a


def _open(a: AutoPay) -> None:
    if a.status in ("cancelled", "ended"):
        raise ApiError(f"This autopay has {a.status}", status_code=409)


async def edit(db: AsyncSession, a: AutoPay, payer: User, body: dict) -> AutoPay:
    _open(a)
    if "billName" in body:
        name = str(body["billName"] or "").strip()[:120]
        if not name:
            raise ApiError("Give it a name")
        a.bill_name = name
    if "amount" in body:
        a.amount = posting.parse_amount(str(body["amount"] or ""))
    if "fromCardId" in body and a.payee_type != "reminder":
        card = await _source(db, payer.id, body["fromCardId"])
        if card.currency != a.currency:
            raise ApiError(f"Choose a {a.currency} wallet")
        a.source_card_id = card.id
    if "endDate" in body:
        a.end_date = _date(body["endDate"])
    if "maxPayments" in body:
        a.max_payments = _positive_int(body["maxPayments"], "maxPayments")
    if "remindDaysBefore" in body:
        a.remind_days_before = _remind(body["remindDaysBefore"])
    if a.payee_type != "reminder":
        a.consent_at = datetime.now(UTC)  # re-confirmed with the PIN
    _schedule(a)
    await db.flush()
    return a


async def pause(db: AsyncSession, a: AutoPay, reason: str | None = None) -> AutoPay:
    _open(a)
    a.status, a.is_active, a.paused_reason = "paused", False, reason
    await db.flush()
    return a


async def resume(db: AsyncSession, a: AutoPay) -> AutoPay:
    """Picks up from the next due date that hasn't passed: missed dates while paused are not charged."""
    if a.status != "paused":
        raise ApiError("Only a paused autopay can be resumed", status_code=409)
    today = datetime.now(UTC).date()
    while (d := due_date(a)) is not None and d < today:
        a.periods_elapsed += 1
    a.status, a.is_active, a.paused_reason = "active", True, None
    _schedule(a)
    await db.flush()
    return a


async def skip_next(db: AsyncSession, a: AutoPay) -> AutoPay:
    _open(a)
    d = due_date(a)
    if d is None:
        raise ApiError("Nothing to skip")
    await db.execute(pg_insert(AutoPayRun).values(id=uuid.uuid4(), autopay_id=a.id, due_date=d, status="skipped",
                                                  attempts=0, amount=a.amount).on_conflict_do_nothing())
    run = await _run(db, a, d)
    if run.status not in ("skipped", "failed") and run.status != "paid":
        if run.status == "retrying":
            raise ApiError("This payment is being retried — pause the autopay instead", status_code=409)
        run.status = "skipped"
    a.periods_elapsed += 1
    _schedule(a)
    await db.flush()
    return a


async def cancel(db: AsyncSession, a: AutoPay) -> AutoPay:
    if a.status == "cancelled":
        return a
    a.status, a.is_active, a.next_payment_date = "cancelled", False, None
    await db.flush()
    return a


async def runs(db: AsyncSession, a: AutoPay, limit: int = 24) -> list[AutoPayRun]:
    return list((await db.execute(select(AutoPayRun).where(AutoPayRun.autopay_id == a.id)
                                  .order_by(AutoPayRun.due_date.desc()).limit(limit))).scalars())


# ─── the engine (worker) ────────────────────────────────────────────────────


async def _run(db: AsyncSession, a: AutoPay, d: date) -> AutoPayRun:
    return (await db.execute(select(AutoPayRun).where(AutoPayRun.autopay_id == a.id, AutoPayRun.due_date == d)
                             .with_for_update().execution_options(populate_existing=True))).scalar_one()


async def _pay(db: AsyncSession, a: AutoPay) -> str:
    reference = f"Autopay: {a.bill_name}"
    if a.payee_type == "wallet":
        from app.services.wallet_service import send_money

        payee = await db.get(User, a.payee_user_id)
        if payee is None:
            raise ApiError("The person you're paying no longer has a BukkaPay account")
        result = await send_money(db, a.user_id, from_card_id=str(a.source_card_id), to_user_id=payee.wallet_id,
                                  amount=f"{a.amount:.2f}", purpose_category="bills_rent")
        return str(result.get("reference") or "")
    from app.services.merchant_service import merchant_pay

    merchant = await db.get(Merchant, a.payee_merchant_id)
    if merchant is None:
        raise ApiError("This business is no longer on BukkaPay")
    tx, _ = await merchant_pay(db, merchant, amount=f"{a.amount:.2f}", payer_id=a.user_id, payer_name=None,
                               reference=reference[:120], from_card_id=a.source_card_id)
    return str(tx.id)


async def process(db: AsyncSession, a: AutoPay, now: datetime) -> str:
    """Handle the current due date of one (locked) autopay. Returns what happened."""
    d = due_date(a)
    if a.status != "active" or d is None or _at(d) > now:
        return "not_due"
    await db.execute(pg_insert(AutoPayRun).values(id=uuid.uuid4(), autopay_id=a.id, due_date=d, status="pending",
                                                  attempts=0, amount=a.amount).on_conflict_do_nothing())
    run = await _run(db, a, d)
    if run.status in ("paid", "skipped", "reminded"):
        a.periods_elapsed += 1  # already settled (e.g. a crash after paying): just move on — never pay twice
        _schedule(a)
        return "already_done"
    if run.status == "failed":
        return "failed"
    if run.status == "retrying" and run.next_attempt_at and run.next_attempt_at > now:
        return "waiting_retry"

    if a.payee_type == "reminder":
        run.status = "reminded"
        await _notify(db, a.user_id, f"{a.bill_name} is due today",
                      f"{_money(a)}{f' to {a.payee_label}' if a.payee_label else ''}. This is a reminder — BukkaPay "
                      "doesn't pay it for you.", NotificationType.ALERT, a.id)
        a.periods_elapsed += 1
        _schedule(a)
        return "reminded"

    run.attempts += 1
    run.amount = a.amount
    try:
        async with db.begin_nested():
            ref = await _pay(db, a)
    except ApiError as e:
        insufficient = getattr(e, "code", None) == "insufficient_funds" or "insufficient" in e.message.lower()
        run.error = e.message[:500]
        if insufficient and run.attempts <= len(RETRY_DELAYS):
            run.status, run.next_attempt_at = "retrying", now + RETRY_DELAYS[run.attempts - 1]
            await _notify(db, a.user_id, f"Autopay {a.bill_name}: not enough money",
                          f"We couldn't pay {_money(a)} to {a.payee_label}. We'll try again at "
                          f"{run.next_attempt_at:%H:%M} UTC — top up your {a.currency} wallet before then.",
                          NotificationType.WARNING, a.id)
            return "retrying"
        run.status, run.next_attempt_at = "failed", None
        a.status, a.is_active = "paused", False
        a.paused_reason = "Not enough money after 3 tries" if insufficient else e.message[:300]
        await _notify(db, a.user_id, f"Autopay {a.bill_name} paused",
                      f"We couldn't pay {_money(a)} to {a.payee_label}: {a.paused_reason}. Nothing was taken. Resume "
                      "it when you're ready — or pay this one manually.", NotificationType.ERROR, a.id)
        return "failed"
    run.status, run.reference, run.paid_at, run.next_attempt_at, run.error = "paid", ref, now, None, None
    a.payments_made = (a.payments_made or 0) + 1
    a.periods_elapsed += 1
    _schedule(a)
    nxt = f" Next: {a.next_payment_date:%d %b}." if a.status == "active" and a.next_payment_date else \
        " That was the last one." if a.status == "ended" else ""
    await _notify(db, a.user_id, f"Autopay paid: {a.bill_name}", f"{_money(a)} to {a.payee_label}.{nxt}",
                  NotificationType.SUCCESS, a.id)
    return "paid"


async def run_due(db: AsyncSession, now: datetime | None = None) -> dict[str, int]:
    """Worker tick: every due or retry-ready autopay, each in its own savepoint and row lock (SKIP LOCKED)."""
    now = now or datetime.now(UTC)
    from app.models.features import FeatureFlag

    flag = await db.get(FeatureFlag, "autopays")
    if flag is not None and flag.status != "live":
        return {"feature_off": 1}  # Admin → Features paused autopays: due payments wait, nothing is lost
    retry_ids = select(AutoPayRun.autopay_id).where(AutoPayRun.status == "retrying", AutoPayRun.next_attempt_at <= now)
    due = list((await db.execute(
        select(AutoPay).where(AutoPay.status == "active",
                              or_(AutoPay.next_payment_date <= now, AutoPay.id.in_(retry_ids)))
        .order_by(AutoPay.next_payment_date).limit(MAX_PER_TICK).with_for_update(skip_locked=True))).scalars())
    counts: dict[str, int] = {}
    for a in due:
        outcome = await process(db, a, now)
        if outcome not in ("not_due", "waiting_retry"):
            counts[outcome] = counts.get(outcome, 0) + 1
    await db.flush()
    return counts


async def remind_upcoming(db: AsyncSession, now: datetime | None = None) -> int:
    """Daily: "R250 to Sipho tomorrow" `remind_days_before` days ahead of each due date (once per due date)."""
    today = (now or datetime.now(UTC)).date()
    sent = 0
    rows = (await db.execute(select(AutoPay).where(AutoPay.status == "active", AutoPay.remind_days_before > 0,
                                                   AutoPay.next_payment_date.is_not(None))
                             .with_for_update(skip_locked=True).limit(2000))).scalars()
    for a in rows:
        d = due_date(a)
        if d is None or a.last_reminded_for == d or not (0 < (d - today).days <= a.remind_days_before):
            continue
        when = "tomorrow" if (d - today).days == 1 else f"on {d:%d %b}"
        card = await db.get(WalletCard, a.source_card_id) if a.source_card_id else None
        balance = Decimal(card.balance) if card is not None else None
        short = balance is not None and balance < a.amount
        msg = (f"{_money(a)} to {a.payee_label} {when}."
               + (f" Your {a.currency} wallet has {balance:,.2f} — top up before then." if short else "")
               if a.payee_type != "reminder" else f"{a.bill_name}: {_money(a)} is due {when}.")
        await _notify(db, a.user_id, f"Autopay {when}: {a.bill_name}", msg,
                      NotificationType.WARNING if short else NotificationType.INFO, a.id)
        a.last_reminded_for = d
        sent += 1
    await db.flush()
    return sent


def as_dict(a: AutoPay, run_rows: list[AutoPayRun] | None = None) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    d = due_date(a) if a.status == "active" else None
    out = {
        "id": str(a.id), "userId": str(a.user_id), "billName": a.bill_name, "amount": f"{a.amount:.2f}",
        "currency": a.currency, "frequency": a.frequency.value if hasattr(a.frequency, "value") else a.frequency,
        "nextPaymentDate": iso(a.next_payment_date), "nextDueDate": iso(d), "isActive": a.is_active,
        "status": a.status, "pausedReason": a.paused_reason,
        "payee": {"type": a.payee_type, "label": a.payee_label,
                  "merchantId": str(a.payee_merchant_id) if a.payee_merchant_id else None},
        "fromCardId": str(a.source_card_id) if a.source_card_id else None, "startDate": iso(a.start_date),
        "endDate": iso(a.end_date), "maxPayments": a.max_payments, "paymentsMade": a.payments_made or 0,
        "remindDaysBefore": a.remind_days_before, "createdAt": iso(a.created_at),
    }
    if run_rows is not None:
        out["runs"] = [{"dueDate": iso(r.due_date), "status": r.status, "attempts": r.attempts,
                        "amount": f"{r.amount:.2f}", "error": r.error, "paidAt": iso(r.paid_at),
                        "nextAttemptAt": iso(r.next_attempt_at)} for r in run_rows]
    return out
