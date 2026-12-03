"""Customer subscriptions to merchants' plans, paid from the customer's wallet.

Rules (each enforced here, on the server):
- No charge without a mandate: the customer accepts the exact wording (amount, currency, how often,
  which wallet, how to cancel) at checkout; it is stored with time, IP, device and platform.
- A renewal never takes more than the mandate's maximum, and only from the mandate's currency.
- One billing attempt per invoice per run, idempotent (one invoice per subscription period; the
  order's idempotency key is the invoice + attempt number), each attempt recorded.
- Failed renewal → past_due; retries after 1, 2 and 4 days; after GRACE_DAYS the subscription
  expires and the invoice is marked uncollectible. Nothing is ever taken "on credit".
- Cancelling stops all future charges at once. By default access runs to the end of the paid
  period (what the checkout disclosed); a merchant may end it immediately.
- Plan changes apply from the next renewal and need a new mandate for the new amount.
- Card payment for subscriptions stays off until Rain confirms recurring card-not-present
  (feature `subscriptions.card_payments`).
"""
from __future__ import annotations

import calendar
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.commerce import payments
from app.core.errors import ApiError
from app.core.logging import log
from app.models.commerce import (
    MarketplaceOrder,
    MarketplacePlan,
    MarketplaceProduct,
    Subscription,
    SubscriptionEvent,
    SubscriptionInvoice,
    SubscriptionMandate,
    SubscriptionPaymentAttempt,
)
from app.models.merchant import Merchant
from app.models.user import User
from app.models.wallet import WalletCard

GRACE_DAYS = 7
RETRY_AFTER_DAYS = (1, 2, 4)
REMINDER_DAYS_BEFORE = 3
INTERVAL_WORDS = {"week": "week", "month": "month", "year": "year"}


def now() -> datetime:
    return datetime.now(UTC)


def add_interval(start: datetime, interval: str, count: int = 1) -> datetime:
    if interval == "week":
        return start + timedelta(weeks=count)
    months = count if interval == "month" else 12 * count if interval == "year" else None
    if months is None:
        raise ValueError(f"not a recurring interval: {interval}")
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])  # 31 Jan + 1 month = 28/29 Feb
    return start.replace(year=year, month=month, day=day)


def every(plan_or_sub) -> str:
    unit = INTERVAL_WORDS[plan_or_sub.interval]
    n = plan_or_sub.interval_count
    return f"every {unit}" if n == 1 else f"every {n} {unit}s"


def mandate_wording(*, merchant_name: str, product_name: str, plan: MarketplacePlan, wallet: WalletCard,
                    trial_days: int) -> str:
    start = f"after a {trial_days}-day free trial" if trial_days else "today"
    return (f"I authorise BukkaPay to take {plan.currency} {plan.price:.2f} {every(plan)} from my "
            f"{wallet.currency} wallet for {product_name} ({plan.name}) from {merchant_name}, starting {start}, "
            f"until I cancel. I can cancel any time in My Subscriptions; no further payments are taken after I "
            f"cancel. Each payment is shown in my wallet history with an invoice.")


async def _event(db: AsyncSession, sub: Subscription, type_: str, actor: str, **data) -> None:
    db.add(SubscriptionEvent(subscription_id=sub.id, type=type_, actor=actor,
                             data={k: (str(v) if isinstance(v, Decimal | datetime | uuid.UUID) else v)
                                   for k, v in data.items()}))


async def _notify(db: AsyncSession, sub: Subscription, title: str, message: str, *, alert: bool = False) -> None:
    from app.models.enums import NotificationType
    from app.services import notification_service

    try:
        await notification_service.create_notification(
            db, sub.customer_id, NotificationType.ALERT if alert else NotificationType.INFO, title, message,
            related_id=str(sub.id), related_type="subscription")
    except Exception as e:  # notifications must never break billing
        log.warning("subscription_notify_failed", error=type(e).__name__)


async def _webhook(db: AsyncSession, sub: Subscription, event: str, **data) -> None:
    from app.merchants import webhooks_out

    await webhooks_out.emit(db, sub.merchant_id, event, {
        "subscriptionId": str(sub.id), "status": sub.status, "currency": sub.currency, "amount": str(sub.amount),
        "currentPeriodEnd": sub.current_period_end.isoformat(), **data})


# ─── start ──────────────────────────────────────────────────────────────────


async def start(db: AsyncSession, *, customer: User, merchant: Merchant, product: MarketplaceProduct,
                 plan: MarketplacePlan, wallet: WalletCard, idempotency_key: str, platform: str | None,
                 ip: str | None, user_agent: str | None) -> tuple[Subscription, MarketplaceOrder | None]:
    live = (await db.execute(select(Subscription).where(
        Subscription.customer_id == customer.id, Subscription.product_id == product.id,
        Subscription.status.in_(("trialing", "active", "past_due"))))).scalar_one_or_none()
    if live is not None:
        raise ApiError("You already subscribe to this product. Change plan in My Subscriptions.", status_code=409)
    # A free trial is for new subscribers only.
    had_before = (await db.execute(select(Subscription.id).where(
        Subscription.customer_id == customer.id, Subscription.product_id == product.id))).first() is not None
    trial_days = 0 if had_before else plan.trial_days

    t = now()
    mandate = SubscriptionMandate(
        customer_id=customer.id, merchant_id=merchant.id, plan_id=plan.id, max_amount=plan.price,
        currency=plan.currency, interval=plan.interval, interval_count=plan.interval_count, payment_method="wallet",
        wording=mandate_wording(merchant_name=merchant.business_name, product_name=product.name, plan=plan,
                                wallet=wallet, trial_days=trial_days),
        accepted_at=t, ip=(ip or "")[:64] or None, user_agent=(user_agent or "")[:500] or None,
        platform=platform)
    db.add(mandate)
    await db.flush()
    period_end = t + timedelta(days=trial_days) if trial_days else add_interval(t, plan.interval, plan.interval_count)
    sub = Subscription(
        customer_id=customer.id, merchant_id=merchant.id, product_id=product.id, plan_id=plan.id,
        mandate_id=mandate.id, status="trialing" if trial_days else "active", payment_method="wallet",
        wallet_id=wallet.id, currency=plan.currency, amount=plan.price, interval=plan.interval,
        interval_count=plan.interval_count, current_period_start=t, current_period_end=period_end,
        next_billing_at=period_end, trial_end=period_end if trial_days else None, failed_attempts=0)
    db.add(sub)
    await db.flush()
    await _event(db, sub, "created", "customer", plan_id=plan.id, trial_days=trial_days, mandate_id=mandate.id)

    order = None
    if not trial_days:
        invoice = await _invoice(db, sub, t, period_end)
        order = await _pay_invoice(db, sub, invoice, customer=customer, merchant=merchant, product=product,
                                   plan=plan, wallet=wallet, kind="subscription_start",
                                   idempotency_key=idempotency_key, raise_on_failure=True)
    await _webhook(db, sub, "subscription.created", trialDays=trial_days)
    await _notify(db, sub, f"Subscribed to {product.name}",
                  f"{plan.currency} {plan.price:.2f} {every(plan)}"
                  + (f" after your {trial_days}-day free trial" if trial_days else "") + ". Cancel any time in My Subscriptions.")
    return sub, order


async def _invoice(db: AsyncSession, sub: Subscription, start_: datetime, end: datetime) -> SubscriptionInvoice:
    existing = (await db.execute(select(SubscriptionInvoice).where(
        SubscriptionInvoice.subscription_id == sub.id, SubscriptionInvoice.period_start == start_))).scalar_one_or_none()
    if existing is not None:
        return existing
    inv = SubscriptionInvoice(number=payments.new_reference("INV"), subscription_id=sub.id,
                              customer_id=sub.customer_id, merchant_id=sub.merchant_id, period_start=start_,
                              period_end=end, currency=sub.currency, amount=sub.amount, status="open", attempts=0)
    db.add(inv)
    await db.flush()
    return inv


async def _pay_invoice(db: AsyncSession, sub: Subscription, invoice: SubscriptionInvoice, *, customer: User,
                       merchant: Merchant, product: MarketplaceProduct, plan: MarketplacePlan, wallet: WalletCard,
                       kind: str, idempotency_key: str, raise_on_failure: bool) -> MarketplaceOrder | None:
    """One attempt. Money moves inside a savepoint, so a failure leaves only the attempt record."""
    mandate = await db.get(SubscriptionMandate, sub.mandate_id)
    if mandate is None or mandate.revoked_at is not None:
        raise ApiError("There is no active payment authorisation for this subscription", status_code=409)
    if invoice.amount > mandate.max_amount or invoice.currency != mandate.currency:
        raise ApiError("This charge is more than you authorised", status_code=409)
    invoice.attempts += 1
    reference = payments.new_reference("ORD")
    try:
        async with db.begin_nested():
            charge = await payments.charge(
                db, customer=customer, wallet=wallet, merchant=merchant, amount=invoice.amount,
                currency=invoice.currency, product="subscription_charge", kind="subscription_charge",
                description=f"Subscription {sub.id} invoice {invoice.number}",
                title=f"{product.name} subscription",
                details={"order_reference": reference, "subscription_id": str(sub.id),
                         "invoice_id": str(invoice.id)})
            order = MarketplaceOrder(
                reference=reference, customer_id=customer.id, merchant_id=merchant.id, product_id=product.id,
                plan_id=plan.id, subscription_id=sub.id, kind=kind, status="paid", currency=invoice.currency,
                amount=invoice.amount, fee=charge.fee, fee_rule_id=charge.fee_rule_id, wallet_id=wallet.id,
                journal_entry_id=charge.entry_id, idempotency_key=idempotency_key[:80])
            db.add(order)
            await db.flush()
    except ApiError as e:
        db.add(SubscriptionPaymentAttempt(invoice_id=invoice.id, attempt_no=invoice.attempts, status="failed",
                                          failure_reason=str(e)[:300]))
        await db.flush()
        if raise_on_failure:
            raise
        return None
    from app.commerce import marketplace

    await marketplace.deliver_automatically(db, order, product)
    invoice.status, invoice.paid_at, invoice.order_id, invoice.fee = "paid", now(), order.id, charge.fee
    db.add(SubscriptionPaymentAttempt(invoice_id=invoice.id, attempt_no=invoice.attempts, status="succeeded",
                                      order_id=order.id))
    await db.flush()
    return order


# ─── renewals (worker) ──────────────────────────────────────────────────────


async def bill(db: AsyncSession, sub: Subscription) -> str:
    """Renew one due subscription. Returns what happened (for the job's log)."""
    t = now()
    if sub.status not in ("trialing", "active", "past_due") or sub.next_billing_at is None or sub.next_billing_at > t:
        return "not_due"
    if sub.cancel_at_period_end and sub.current_period_end <= t:
        sub.status, sub.next_billing_at = "cancelled", None
        await _event(db, sub, "ended", "system", reason="cancelled at period end")
        await _webhook(db, sub, "subscription.cancelled")
        return "ended"
    customer = await db.get(User, sub.customer_id)
    merchant = await db.get(Merchant, sub.merchant_id)
    product = await db.get(MarketplaceProduct, sub.product_id)
    wallet = await db.get(WalletCard, sub.wallet_id)

    # A plan change waiting for this renewal (accepted with its own mandate).
    if sub.pending_plan_id:
        new_plan = await db.get(MarketplacePlan, sub.pending_plan_id)
        if new_plan is not None and new_plan.active:
            sub.plan_id, sub.amount = new_plan.id, new_plan.price
            sub.interval, sub.interval_count = new_plan.interval, new_plan.interval_count
            await _event(db, sub, "plan_changed", "system", plan_id=new_plan.id)
        sub.pending_plan_id = None
    plan = await db.get(MarketplacePlan, sub.plan_id)

    start_ = sub.current_period_end  # a retry bills the same period again (same invoice)
    end = add_interval(start_, sub.interval, sub.interval_count)
    invoice = await _invoice(db, sub, start_, end)
    unavailable = (customer is None or customer.frozen or merchant is None or wallet is None
                   or product is None or product.status not in ("published", "suspended"))
    order = None
    if not unavailable:
        order = await _pay_invoice(db, sub, invoice, customer=customer, merchant=merchant, product=product, plan=plan,
                                   wallet=wallet, kind="subscription_renewal",
                                   idempotency_key=f"inv:{invoice.id}:{invoice.attempts + 1}", raise_on_failure=False)
    if order is not None:
        sub.status, sub.failed_attempts, sub.grace_until = "active", 0, None
        sub.current_period_start, sub.current_period_end, sub.next_billing_at = start_, end, end
        sub.trial_end = sub.trial_end if sub.trial_end and sub.trial_end > t else None
        await _event(db, sub, "renewed", "system", invoice=invoice.number, order=order.reference)
        await _webhook(db, sub, "subscription.renewed", invoiceNumber=invoice.number, orderReference=order.reference)
        await _notify(db, sub, f"{product.name} renewed",
                      f"{sub.currency} {invoice.amount:.2f} paid. Next payment {end:%d %b %Y}.")
        return "renewed"

    sub.failed_attempts += 1
    if sub.grace_until is None:
        sub.grace_until = t + timedelta(days=GRACE_DAYS)
    if t >= sub.grace_until:
        sub.status, sub.next_billing_at = "expired", None
        invoice.status = "uncollectible"
        await _event(db, sub, "expired", "system", invoice=invoice.number)
        await _webhook(db, sub, "subscription.expired", invoiceNumber=invoice.number)
        await _notify(db, sub, f"{product.name if product else 'Subscription'} ended",
                      "We couldn't take the payment and the grace period is over.", alert=True)
        return "expired"
    sub.status = "past_due"
    delay = RETRY_AFTER_DAYS[min(sub.failed_attempts - 1, len(RETRY_AFTER_DAYS) - 1)]
    sub.next_billing_at = min(t + timedelta(days=delay), sub.grace_until)
    await _event(db, sub, "payment_failed", "system", invoice=invoice.number, attempt=invoice.attempts)
    await _webhook(db, sub, "subscription.payment_failed", invoiceNumber=invoice.number)
    await _notify(db, sub, "Subscription payment failed",
                  f"We couldn't take {sub.currency} {invoice.amount:.2f} for "
                  f"{product.name if product else 'your subscription'}. Top up your {sub.currency} wallet; we'll try "
                  f"again {sub.next_billing_at:%d %b}. It ends on {sub.grace_until:%d %b} if unpaid.", alert=True)
    return "failed"


async def run_due(session_factory, *, limit: int = 200) -> dict:
    """Worker entry point: renew everything due, one subscription per transaction."""
    counts: dict[str, int] = {}
    async with session_factory() as db:
        ids = (await db.execute(select(Subscription.id).where(
            Subscription.status.in_(("trialing", "active", "past_due")), Subscription.next_billing_at <= now())
            .order_by(Subscription.next_billing_at).limit(limit))).scalars().all()
    for sid in ids:
        async with session_factory() as db:
            sub = (await db.execute(select(Subscription).where(Subscription.id == sid).with_for_update(
                skip_locked=True))).scalar_one_or_none()
            if sub is None:
                continue
            try:
                outcome = await bill(db, sub)
                await db.commit()
            except Exception as e:
                await db.rollback()
                outcome = "error"
                log.error("subscription_billing_error", subscription_id=str(sid), error=type(e).__name__)
            counts[outcome] = counts.get(outcome, 0) + 1
    return counts


async def send_reminders(session_factory) -> int:
    """Remind customers before monthly-or-longer renewals (once per period)."""
    sent = 0
    async with session_factory() as db:
        soon = now() + timedelta(days=REMINDER_DAYS_BEFORE)
        subs = (await db.execute(select(Subscription).where(
            Subscription.status.in_(("active", "trialing")), Subscription.cancel_at_period_end.is_(False),
            Subscription.next_billing_at <= soon, Subscription.next_billing_at > now(),
            Subscription.interval.in_(("month", "year"))))).scalars().all()
        for sub in subs:
            if sub.reminder_sent_for == sub.next_billing_at:
                continue
            product = await db.get(MarketplaceProduct, sub.product_id)
            await _notify(db, sub, "Upcoming renewal",
                          f"{product.name if product else 'Your subscription'} renews on {sub.next_billing_at:%d %b %Y}: "
                          f"{sub.currency} {sub.amount:.2f}. Cancel before then in My Subscriptions if you don't want it.")
            sub.reminder_sent_for = sub.next_billing_at
            sent += 1
        await db.commit()
    return sent


# ─── customer / merchant actions ────────────────────────────────────────────


async def cancel(db: AsyncSession, sub: Subscription, *, by: str, immediately: bool = False,
                 reason: str | None = None) -> Subscription:
    if sub.status in ("cancelled", "expired"):
        raise ApiError(f"This subscription is already {sub.status}")
    t = now()
    sub.cancelled_at, sub.cancelled_by, sub.cancel_reason = t, by, (reason or "").strip()[:300] or None
    mandate = await db.get(SubscriptionMandate, sub.mandate_id)
    if mandate is not None and mandate.revoked_at is None:
        mandate.revoked_at, mandate.revoked_by = t, by  # no more charges, whatever happens next
    if immediately or sub.status in ("past_due", "trialing"):
        # Nothing paid is cut short: an unpaid or trial period simply ends now.
        if sub.status == "trialing" or immediately:
            sub.current_period_end = min(sub.current_period_end, t) if sub.status != "active" else sub.current_period_end
        sub.status, sub.next_billing_at = "cancelled", None
    else:
        sub.cancel_at_period_end = True
        sub.next_billing_at = sub.current_period_end  # the job ends it then, without charging
    sub.pending_plan_id = None
    await _event(db, sub, "cancelled", by, immediately=immediately, reason=sub.cancel_reason)
    await _webhook(db, sub, "subscription.cancelled", cancelledBy=by, endsAt=sub.current_period_end.isoformat())
    await db.flush()
    return sub


async def change_plan(db: AsyncSession, sub: Subscription, plan: MarketplacePlan, *, customer: User,
                      ip: str | None, user_agent: str | None, platform: str | None) -> Subscription:
    if sub.status not in ("active", "trialing"):
        raise ApiError("Only an active subscription can change plan")
    if plan.product_id != sub.product_id or not plan.active or plan.interval == "one_time":
        raise ApiError("Choose another plan of the same product")
    if plan.id == sub.plan_id:
        raise ApiError("You're already on this plan")
    if plan.currency != sub.currency:
        raise ApiError("The new plan must be in the same currency")
    merchant = await db.get(Merchant, sub.merchant_id)
    product = await db.get(MarketplaceProduct, sub.product_id)
    wallet = await db.get(WalletCard, sub.wallet_id)
    old = await db.get(SubscriptionMandate, sub.mandate_id)
    mandate = SubscriptionMandate(
        customer_id=customer.id, merchant_id=sub.merchant_id, plan_id=plan.id, max_amount=plan.price,
        currency=plan.currency, interval=plan.interval, interval_count=plan.interval_count, payment_method="wallet",
        wording=mandate_wording(merchant_name=merchant.business_name, product_name=product.name, plan=plan,
                                wallet=wallet, trial_days=0) + f" This plan applies from {sub.current_period_end:%d %b %Y}.",
        accepted_at=now(), ip=(ip or "")[:64] or None, user_agent=(user_agent or "")[:500] or None, platform=platform)
    db.add(mandate)
    await db.flush()
    if old is not None and old.revoked_at is None:
        old.revoked_at, old.revoked_by = now(), "customer"
    sub.mandate_id, sub.pending_plan_id = mandate.id, plan.id
    await _event(db, sub, "plan_change_scheduled", "customer", plan_id=plan.id, effective=sub.current_period_end)
    await db.flush()
    return sub


async def retry_now(db: AsyncSession, sub: Subscription) -> str:
    if sub.status != "past_due":
        raise ApiError("Only a subscription with a failed payment can be retried")
    sub.next_billing_at = now()
    return await bill(db, sub)


async def change_wallet(db: AsyncSession, sub: Subscription, customer: User, wallet_id) -> Subscription:
    wallet = await payments.own_wallet(db, customer, wallet_id, sub.currency)
    sub.wallet_id = wallet.id
    await _event(db, sub, "payment_method_changed", "customer", wallet_id=wallet.id)
    await db.flush()
    return sub


def present(sub: Subscription, product: MarketplaceProduct | None = None, plan: MarketplacePlan | None = None,
            merchant_name: str | None = None) -> dict:
    return {
        "id": str(sub.id), "status": sub.status, "productId": str(sub.product_id),
        "productName": product.name if product else None, "logoUrl": product.logo_url if product else None,
        "planId": str(sub.plan_id), "planName": plan.name if plan else None, "merchantName": merchant_name,
        "currency": sub.currency, "amount": str(sub.amount), "interval": sub.interval,
        "intervalCount": sub.interval_count, "every": every(sub), "paymentMethod": sub.payment_method,
        "walletId": str(sub.wallet_id), "currentPeriodStart": sub.current_period_start.isoformat(),
        "currentPeriodEnd": sub.current_period_end.isoformat(),
        "nextBillingAt": sub.next_billing_at.isoformat() if sub.next_billing_at else None,
        "trialEnd": sub.trial_end.isoformat() if sub.trial_end else None,
        "cancelAtPeriodEnd": sub.cancel_at_period_end,
        "cancelledAt": sub.cancelled_at.isoformat() if sub.cancelled_at else None,
        "graceUntil": sub.grace_until.isoformat() if sub.grace_until else None,
        "pendingPlanId": str(sub.pending_plan_id) if sub.pending_plan_id else None,
        "createdAt": sub.created_at.isoformat() if sub.created_at else None,
    }
