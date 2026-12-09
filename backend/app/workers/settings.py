"""ARQ worker settings. Run with:

    arq app.workers.settings.WorkerSettings

Runs as a separate Railway service from the API (Railway service `worker`, start command `arq worker.WorkerSettings`)
so periodic sweeps and any future enqueued jobs don't compete with
request-handling capacity.
"""

from arq.connections import RedisSettings
from arq.cron import cron

from app.core.config import get_settings
from app.core.logging import configure_logging, log
from app.workers.tasks import (
    bill_customer_subscriptions,
    charge_monthly_card_maintenance_fees,
    collect_card_overdrafts,
    daily_reconciliation,
    escalate_refund_requests,
    expire_agent_cash_out_codes,
    expire_card_holds,
    expire_fx_quotes,
    expire_payout_quotes,
    expire_pos_sessions,
    issue_pending_cards,
    poll_card_topups,
    poll_paynow_payments,
    process_outbox,
    prune_api_request_logs,
    purge_closed_accounts,
    purge_expired_kyc_records,
    reconcile_payouts,
    reconcile_smile_verifications,
    refresh_fx_rates,
    release_due_escrows,
    remind_autopays,
    renew_merchant_plans,
    rescreen_customers,
    run_autopays,
    send_merchant_fee_statements,
    subscription_renewal_reminders,
    support_housekeeping,
    sweep_expired_claim_payments,
    sweep_expired_payment_requests,
    sweep_expired_rent_payment_links,
    track_customs_documents,
    treasury_rebalance,
    weekly_settlement_run,
)


async def on_startup(ctx: dict) -> None:
    configure_logging(get_settings().env)
    log.info("worker_startup")


async def on_shutdown(ctx: dict) -> None:
    log.info("worker_shutdown")


def _redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: list = []
    cron_jobs = [
        cron(sweep_expired_claim_payments, minute=set(range(0, 60, 5))),
        cron(sweep_expired_payment_requests, minute=set(range(0, 60, 5))),
        cron(sweep_expired_rent_payment_links, minute=set(range(0, 60, 5))),
        # hourly in bounded batches; idempotent per card per 30 days
        cron(charge_monthly_card_maintenance_fees, minute=0),
        cron(issue_pending_cards, minute=set(range(0, 60, 2))),
        cron(run_autopays, minute={1, 16, 31, 46}),
        cron(remind_autopays, hour=15, minute=5),  # 17:05 SAST, the day before
        cron(expire_card_holds, minute=15),
        cron(collect_card_overdrafts, minute=set(range(0, 60, 5))),
        # every 10 seconds: outbox delivery (sandbox settlements, merchant webhooks)
        cron(process_outbox, second=set(range(0, 60, 10))),
        cron(expire_fx_quotes, minute=set(range(0, 60, 5))),
        cron(daily_reconciliation, hour=2, minute=30),
        cron(rescreen_customers, hour=3, minute=15),
        cron(expire_payout_quotes, minute=set(range(0, 60, 5))),
        cron(reconcile_payouts, hour=4, minute=0),
        # BukkaPay fee statements for last month, emailed once per business (idempotent; runs daily)
        cron(send_merchant_fee_statements, hour=6, minute=30),
        cron(release_due_escrows, minute=set(range(0, 60, 10))),
        # hourly: merchant plan renewals and scheduled downgrades
        cron(renew_merchant_plans, minute=50),
        # identity records: retention-period destruction (daily) and Smile ID verdict reconciliation
        cron(purge_expired_kyc_records, hour=3, minute=45),
        cron(reconcile_smile_verifications, minute=set(range(3, 60, 10))),
        cron(track_customs_documents, hour=7, minute=30),
        cron(expire_pos_sessions, second={5}),
        cron(bill_customer_subscriptions, minute={5, 35}),
        cron(subscription_renewal_reminders, hour=8, minute=15),
        cron(prune_api_request_logs, hour=3, minute=40),
        cron(escalate_refund_requests, hour=9, minute=5),
        cron(poll_paynow_payments, minute=set(range(0, 60, 2))),
        cron(poll_card_topups, minute=set(range(1, 60, 2))),
        cron(expire_agent_cash_out_codes, minute=set(range(0, 60, 2))),
        # Mondays 06:00 UTC: cross-border bulk settlement run for treasury
        cron(weekly_settlement_run, weekday=0, hour=6, minute=0),
        cron(purge_closed_accounts, hour=2, minute=45),
        # every 30 s: swap pairs re-priced from live market rates (+ buffer; spread on top)
        cron(refresh_fx_rates, second={0, 30}),
        cron(support_housekeeping, minute=20),
        # every 10 min: Rain USDC collateral top-up from Yellow Card custody; custody shortfall alerts
        cron(treasury_rebalance, minute=set(range(3, 60, 10))),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = _redis_settings()
