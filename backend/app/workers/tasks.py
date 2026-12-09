"""ARQ background jobs.

Scope note: these are periodic *housekeeping* sweeps only — they mark
already-unusable rows as expired for accurate admin-panel/API visibility.
None of them change actual user-facing behavior, because every read path
that matters (claim verification, payment-request status checks, rent
payment link lookups) already enforces expiry at request time regardless
of what's stored in `status`. That was also true of the original Node app,
which never ran any sweep at all.

Autopays run here too (run_autopays every 15 minutes, remind_autopays daily): the
engine and its rules (retries, pausing, reminders) live in app.autopays.service.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update

from app.core.logging import log
from app.db.base import get_session_factory
from app.ledger import accounts as ledger_accounts
from app.ledger import posting
from app.models.claim_payment import ClaimPayment
from app.models.enums import (
    ClaimPaymentStatus,
    LinkStatus,
    NotificationType,
    PaymentRequestStatus,
    TransactionType,
)
from app.models.misc import PaymentRequest
from app.models.rental import RentPaymentLink
from app.models.wallet import Transaction, WalletCard
from app.network import fees
from app.services import notification_service
from app.services.platform_wallet_service import PLATFORM_WALLET_ID


async def sweep_expired_claim_payments(ctx: dict) -> int:
    session_factory = get_session_factory()
    async with session_factory() as db:
        now = datetime.now(UTC)
        result = await db.execute(
            update(ClaimPayment)
            .where(
                ClaimPayment.status == ClaimPaymentStatus.PENDING,
                ClaimPayment.claimed.is_(False),
                ClaimPayment.expires_at < now,
            )
            .values(status=ClaimPaymentStatus.EXPIRED)
        )
        await db.commit()
        count = result.rowcount or 0
        if count:
            log.info("sweep_expired_claim_payments", count=count)
        return count


async def sweep_expired_payment_requests(ctx: dict) -> int:
    session_factory = get_session_factory()
    async with session_factory() as db:
        now = datetime.now(UTC)
        result = await db.execute(
            update(PaymentRequest)
            .where(
                PaymentRequest.status == PaymentRequestStatus.PENDING,
                PaymentRequest.expires_at.is_not(None),
                PaymentRequest.expires_at < now,
            )
            .values(status=PaymentRequestStatus.EXPIRED)
        )
        await db.commit()
        count = result.rowcount or 0
        if count:
            log.info("sweep_expired_payment_requests", count=count)
        return count


async def sweep_expired_rent_payment_links(ctx: dict) -> int:
    session_factory = get_session_factory()
    async with session_factory() as db:
        now = datetime.now(UTC)
        result = await db.execute(
            update(RentPaymentLink)
            .where(
                RentPaymentLink.status == LinkStatus.PENDING,
                RentPaymentLink.expires_at.is_not(None),
                RentPaymentLink.expires_at < now,
            )
            .values(status=LinkStatus.EXPIRED)
        )
        await db.commit()
        count = result.rowcount or 0
        if count:
            log.info("sweep_expired_rent_payment_links", count=count)
        return count


MAINTENANCE_BATCH = 1000


async def charge_monthly_card_maintenance_fees(ctx: dict) -> int:
    """Admin-configured "virtual_card.monthly_fee" (Platform Pricing), charged
    once per card per rolling 30 days from issuance/last charge. Runs daily —
    the last_maintenance_fee_at check makes it idempotent regardless of how
    often the cron fires. Cards with insufficient balance are skipped (the
    balance >= 0 check constraint forbids ever going negative) and notified
    instead of charged, so a fee never silently fails to appear anywhere."""
    from app.models.cards import IssuedCard
    from app.models.user import User

    session_factory = get_session_factory()
    async with session_factory() as db:
        now = datetime.now(UTC)
        cutoff = now - timedelta(days=30)
        # Only wallets carrying a live network-issued card are charged — the
        # fee pays for the card. The 30 days start when that card was issued.
        result = await db.execute(
            select(WalletCard)
            .join(User, WalletCard.user_id == User.id)
            .join(IssuedCard, IssuedCard.wallet_card_id == WalletCard.id)
            .where(
                User.wallet_id != PLATFORM_WALLET_ID,
                IssuedCard.status.in_(("active", "frozen")),
                IssuedCard.issuer_card_id.is_not(None),
                (WalletCard.last_maintenance_fee_at.is_(None) & (IssuedCard.created_at < cutoff))
                | (WalletCard.last_maintenance_fee_at < cutoff),
            )
            .order_by(WalletCard.id)
            .limit(MAINTENANCE_BATCH)
        )
        due_cards = list(result.scalars().all())

        charged = 0
        for card in due_cards:
            owner = await db.get(User, card.user_id)
            monthly_fee = (
                await fees.compute(db, "card_maintenance", Decimal(0), currency=card.currency,
                                   country=owner.residence_country if owner else None)
            ).fee
            if monthly_fee <= 0:
                continue
            if card.balance < monthly_fee:
                # Not attempted: an empty wallet is never charged (no failed
                # charge). The fee stays due and is taken on the first daily
                # run after a top-up. The person is told once, not daily.
                from app.models.notification import Notification

                told = (await db.execute(
                    select(Notification.id).where(
                        Notification.user_id == card.user_id, Notification.related_id == str(card.id),
                        Notification.title == "Card fee due", Notification.created_at >= now - timedelta(days=30),
                    ).limit(1)
                )).scalar_one_or_none()
                if told is None:
                    await notification_service.create_notification(
                        db, card.user_id, NotificationType.INFO, "Card fee due",
                        f'The {monthly_fee} {card.currency} monthly fee for "{card.title}" will be taken '
                        "automatically after your next top-up.",
                        related_id=str(card.id), related_type="card",
                    )
                continue

            try:
                async with db.begin_nested():
                    await posting.post(
                        db, kind="card_maintenance_fee",
                        description=f"Monthly maintenance fee for card {card.id}",
                        legs=[
                            posting.debit(await ledger_accounts.wallet_account(db, card), monthly_fee),
                            posting.credit(await ledger_accounts.fee_revenue(db, card.currency), monthly_fee),
                        ],
                    )
            except posting.InsufficientFunds:
                # Balance dropped between the scan and the lock — retry tomorrow.
                continue
            card.last_maintenance_fee_at = now
            db.add(Transaction(
                user_id=card.user_id,
                card_id=card.id,
                title=f'Monthly Maintenance Fee ("{card.title}")',
                category="card_fee",
                amount=monthly_fee,
                type=TransactionType.DEBIT,
                icon="card",
            ))
            await notification_service.create_notification(
                db, card.user_id, NotificationType.INFO, "Card Maintenance Fee",
                f'{monthly_fee} {card.currency} monthly fee deducted from "{card.title}"',
                related_id=str(card.id), related_type="card",
            )
            charged += 1

        await db.commit()
        if due_cards:
            log.info("charge_monthly_card_maintenance_fees", charged=charged, skipped=len(due_cards) - charged)
        return charged


async def process_outbox(ctx: dict) -> int:
    """Deliver due outbox events (sandbox settlements, merchant webhooks)."""
    from app.network import outbox

    done = await outbox.process_due(get_session_factory())
    if done:
        log.info("outbox_processed", count=done)
    return done


async def expire_fx_quotes(ctx: dict) -> int:
    from app.models.platform import FxQuote

    async with get_session_factory()() as db:
        result = await db.execute(
            update(FxQuote).where(FxQuote.status == "open", FxQuote.expires_at <= datetime.now(UTC))
            .values(status="expired")
        )
        await db.commit()
        return result.rowcount or 0


async def daily_reconciliation(ctx: dict) -> None:
    from app.reconciliation import engine

    async with get_session_factory()() as db:
        await engine.run_ledger_integrity(db, started_by="system:daily")
        await db.commit()
    # Tamper seals: any forged or edited ledger row is reported loudly.
    from app.ledger import integrity

    async with get_session_factory()() as db:
        rep = await integrity.verify(db)
    if rep.ok:
        log.info("ledger_seal_check_ok", checked=rep.entries_checked, legacy=rep.legacy_unsealed)
    else:
        log.error("ledger_integrity_failed", tampered=rep.tampered[:20], unbalanced=rep.unbalanced[:20],
                  mismatches=rep.projection_mismatches[:20])
    # Safeguarding: every active Access Bank trust account needs a fresh statement balance for proof of reserve.
    from app.integrations import access_bank

    async with get_session_factory()() as db:
        overdue = await access_bank.overdue_statements(db)
    if overdue:
        log.error("safeguarding_statement_overdue", accounts=overdue)


async def expire_payout_quotes(ctx: dict) -> int:
    from app.payouts import service as payout_service

    async with get_session_factory()() as db:
        n = await payout_service.expire_quotes(db)
        await db.commit()
    return n


async def reconcile_payouts(ctx: dict) -> dict:
    """Daily: yesterday's payout statement from the rail vs our ledger."""
    from app.core.config import get_settings
    from app.payouts import service as payout_service

    rail = get_settings().payout_rail
    async with get_session_factory()() as db:
        # Statement days are UTC days, like completed_at.
        summary = await payout_service.reconcile(db, rail, datetime.now(UTC).date() - timedelta(days=1))
        await db.commit()
    log.info("reconcile_payouts", rail=rail, **{k: v for k, v in summary.items() if k != "error"})
    return summary


async def send_merchant_fee_statements(ctx: dict) -> int:
    """Daily: last month's BukkaPay fee statement to every business that paid fees (each emailed once)."""
    from app.merchants import statements

    async with get_session_factory()() as db:
        sent = await statements.send_monthly_fee_statements(db)
        await db.commit()
    log.info("merchant_fee_statements", sent=sent)
    return sent


async def rescreen_customers(ctx: dict) -> int:
    """Sanctions lists change daily: rescreen verified customers monthly."""
    from app.network import compliance

    async with get_session_factory()() as db:
        n = await compliance.rescreen_due(db)
        await db.commit()
    if n:
        log.info("rescreen_customers", screened=n)
    return n


async def issue_pending_cards(ctx: dict) -> int:
    """Safety net for the outbox: issue cards for wallets that have none, or
    whose owner has since passed KYC."""
    from app.cards import service as card_service

    async with get_session_factory()() as db:
        issued = await card_service.sweep_unissued(db)
        await db.commit()
    if issued:
        log.info("issue_pending_cards", issued=issued)
    return issued


async def expire_card_holds(ctx: dict) -> int:
    from app.cards import processing

    async with get_session_factory()() as db:
        n = await processing.expire_stale_holds(db)
        await db.commit()
    if n:
        log.info("expire_card_holds", expired=n)
    return n


async def collect_card_overdrafts(ctx: dict) -> int:
    from app.cards import processing

    async with get_session_factory()() as db:
        n = await processing.collect_overdrafts(db)
        await db.commit()
    if n:
        log.info("collect_card_overdrafts", collected=n)
    return n


async def release_due_escrows(ctx: dict) -> int:
    """Trade escrows that nobody disputed are released to the supplier once
    their auto-release date passes (the buyer was told the date upfront)."""
    from app.trade import service as trade

    async with get_session_factory()() as db:
        n = await trade.release_due(db)
        await db.commit()
    if n:
        log.info("release_due_escrows", released=n)
    return n


async def renew_merchant_plans(ctx: dict) -> dict:
    """Merchant plan renewals and scheduled changes, paid from the business
    balance; unpaid ones retry daily for a week, then fall back to the free
    default plan. Never overdraws."""
    from app.plans import service as plans

    async with get_session_factory()() as db:
        counts = await plans.renew_due(db)
        await db.commit()
    if any(counts.values()):
        log.info("renew_merchant_plans", **counts)
    return counts


async def expire_agent_cash_out_codes(ctx: dict) -> int:
    """Unused cash-out codes past their expiry: the held money goes back to
    the customer's wallet."""
    from app.agents import service as agents

    async with get_session_factory()() as db:
        n = await agents.expire_codes(db)
        await db.commit()
    if n:
        log.info("expire_agent_cash_out_codes", expired=n)
    return n

async def weekly_settlement_run(ctx: dict) -> str | None:
    """Mondays: net the cross-border book pools into a settlement run for
    treasury. A plan only; nothing is booked until transfers are made and a
    second admin approves each one."""
    from app.core.errors import ApiError
    from app.network import settlement

    async with get_session_factory()() as db:
        try:
            batch = await settlement.generate(db, actor="system:weekly")
        except ApiError as e:  # a run is still in progress: leave it
            log.info("weekly_settlement_skipped", reason=e.message)
            return None
        await db.commit()
    if batch is not None:
        log.info("weekly_settlement_run", reference=batch.reference)
        return batch.reference
    return None

async def purge_closed_accounts(ctx: dict) -> int:
    """Daily: identity details of closed accounts past the legal retention period are deleted."""
    from app.services import account_closure

    async with get_session_factory()() as db:
        n = await account_closure.purge_expired(db)
        await db.commit()
    if n:
        log.info("purge_closed_accounts", purged=n)
    return n

async def refresh_fx_rates(ctx: dict) -> dict:
    """Every 30 s: re-price swap pairs from live market rates (app.services.fx_feed)."""
    from app.services import fx_feed

    async with get_session_factory()() as db:
        status = await fx_feed.refresh(db)
        await db.commit()
    return status

async def support_housekeeping(ctx: dict) -> dict:
    """Hourly: tickets waiting on the customer for 7 days are resolved; resolved for 7 days are closed."""
    from app.support import service as support

    async with get_session_factory()() as db:
        counts = await support.sweep(db)
        await db.commit()
    return counts


async def treasury_rebalance(ctx: dict) -> str | None:
    """Every 10 minutes: Rain USDC collateral vs. USD liabilities; custody shortfall alerts."""
    from app.services import treasury_sync

    async with get_session_factory()() as db:
        row = await treasury_sync.run(db, trigger="auto")
        await db.commit()
    return row.status if row else None


async def bill_customer_subscriptions(ctx: dict) -> dict:
    """Customers' marketplace subscriptions: renew what is due (one per transaction), retry failed
    payments on schedule, end cancelled/expired ones. app.commerce.subscriptions."""
    from app.commerce import subscriptions

    counts = await subscriptions.run_due(get_session_factory())
    if counts:
        log.info("bill_customer_subscriptions", **counts)
    return counts


async def subscription_renewal_reminders(ctx: dict) -> dict:
    from app.commerce import subscriptions

    sent = await subscriptions.send_reminders(get_session_factory())
    return {"sent": sent}


async def prune_api_request_logs(ctx: dict) -> dict:
    """Merchant-API request logs are kept 90 days (app.developer.service)."""
    from app.developer import service as dev

    async with get_session_factory()() as db:
        removed = await dev.prune_logs(db)
        await db.commit()
    return {"removed": removed}


async def escalate_refund_requests(ctx: dict) -> dict:
    """Marketplace refund requests a merchant didn't answer go to BukkaPay support."""
    from app.commerce import marketplace

    async with get_session_factory()() as db:
        n = await marketplace.escalate_stale_refund_requests(db)
        await db.commit()
    return {"escalated": n}


async def poll_card_topups(ctx: dict) -> dict:
    """Confirm pending card top-ups whose notification may have been lost (no-op while card top-ups are off)."""
    from app.integrations import card_acquirers

    if card_acquirers.mode() == "off":
        return {"polled": 0}
    from app.payments import card_topup

    async with get_session_factory()() as db:
        n = await card_topup.poll_pending(db)
        await db.commit()
    return {"polled": n}


async def poll_paynow_payments(ctx: dict) -> dict:
    """Confirm pending Paynow payments whose status update may have been lost (no-op while Paynow is off)."""
    from app.integrations import paynow

    if paynow.mode() == "off":
        return {"polled": 0}
    from app.payments import paynow_service

    async with get_session_factory()() as db:
        n = await paynow_service.poll_pending(db)
        await db.commit()
    return {"polled": n}


async def purge_expired_kyc_records(ctx: dict) -> dict:
    """Daily: identity images and personal fields past their FICA retention period are destroyed (POPIA s14);
    legal holds are skipped; never-submitted uploads go after KYC_ORPHAN_UPLOAD_DAYS. app.kyc.records."""
    from app.kyc import records

    async with get_session_factory()() as db:
        done = await records.purge_expired(db)
    if any(done.values()):
        log.info("kyc_purge", **done)
    return done


async def expire_pos_sessions(ctx: dict) -> int:
    """Every minute: POS Connect checkout codes past their lifetime → expired (+ webhook)."""
    from app.pos import service as pos

    async with get_session_factory()() as db:
        return await pos.expire_due(db)


async def track_customs_documents(ctx: dict) -> dict:
    """Daily: reminders and overdue alerts for post-import customs documents (app.trade_compliance.customs)."""
    from app.trade_compliance import customs

    async with get_session_factory()() as db:
        return await customs.run(db)


async def reconcile_smile_verifications(ctx: dict) -> int:
    """Every 10 minutes: Smile ID verdicts whose webhook didn't arrive (app.kyc.smile.reconcile)."""
    from app.kyc import smile

    async with get_session_factory()() as db:
        return await smile.reconcile(db)


async def run_autopays(ctx: dict) -> dict:
    """Every 15 minutes: pay due autopays and retries (each due date at most once)."""
    from app.autopays import service as autopays

    async with get_session_factory()() as db:
        counts = await autopays.run_due(db)
        await db.commit()
    if counts:
        log.info("autopays_run", **counts)
    return counts


async def remind_autopays(ctx: dict) -> int:
    """Daily: reminders ahead of autopay due dates."""
    from app.autopays import service as autopays

    async with get_session_factory()() as db:
        sent = await autopays.remind_upcoming(db)
        await db.commit()
    log.info("autopay_reminders", sent=sent)
    return sent
