# Resilience — Stage 1 (decided 2026-12-09)

Goal: one crash, one bad deploy or one lost database day doesn't take BukkaPay down or lose money records.
Stage 2 (AWS af-south-1 warm standby behind Cloudflare failover) is deliberately **not** in scope.

## Today (read from Railway, 2026-12-09)

| Service | Copies | Health check | Notes |
|---|---|---|---|
| BukkaPay-Backend (API) | 1 | `/healthz` (120 s) | uvicorn, `WEB_CONCURRENCY` default 4 |
| worker (arq) | 1 | — | cron + queues; jobs are idempotent / locked |
| Redis | 1 | — | volume, `--save 60 1` |
| Database | Supabase (pooler 6543) | — | Supabase daily backups |

## Changes

1. **API: 2 replicas.** Safe: no in-process state that matters (feature switches sync within 10 s; rate limits, PIN lockout,
   idempotency live in Redis/Postgres). Set `WEB_CONCURRENCY=2` so total workers (2 × 2) and RAM stay about the same.
   *Railway → BukkaPay-Backend → Settings → Deploy → Replicas: 2.*
2. **Readiness check `/readyz`** (shipped in code): 200 only when that copy reaches Postgres and Redis within 2 s.
   After the release containing it is live: *Settings → Deploy → Healthcheck Path: `/readyz`* — a deploy that can't reach
   the database never takes traffic.
3. **Restart policy**: keep `ON_FAILURE`, max retries 10 (API and worker).
4. **Supabase point-in-time recovery** (paid add-on, owner buys it): *Supabase → Project settings → Add-ons → PITR, 7 days.*
   Lets us restore to any second in the last 7 days (e.g. just before a bad migration or a mass-delete).
5. **Worker stays at 1 copy** (cron schedules must not double-fire). If it dies, Railway restarts it; money jobs resume from
   the outbox and are idempotent.
6. **Redis**: single copy with disk persistence. Losing it loses rate-limit counters and queued jobs, not money (ledger is in
   Postgres; outbox re-dispatches). Acceptable at Stage 1.

## Restore drill (do quarterly; first one before launch)

1. Supabase → Database → Backups → *Restore to new project* (never over production) at a chosen time.
2. Point a **local** API at it (`DATABASE_URL=…`) and check: the ledger balances (same queries as
   `tests/test_ledger.assert_ledger_consistent`), the latest journal entry is present, Admin → Ledger seal verifies.
3. Record: time taken, data loss window, problems. Delete the restored project.

## When something breaks

- API copy crash → the other copy keeps serving; Railway restarts the dead one.
- Bad deploy → `/readyz` fails → Railway keeps the old deploy. Manual: *Deployments → previous → Redeploy*.
- Database incident → Supabase status page; if data is damaged, restore (above) to a new project, verify, then switch
  `DATABASE_URL` (owner approves; Railway variables change).
- Railway outage → wait (Stage 1 accepts this). Revisit Stage 2 if it happens more than once a quarter.
