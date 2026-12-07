# Deployment guide

## Map

| Component | Host | Deployed by | Source |
|---|---|---|---|
| API (FastAPI, uvicorn) | Railway service `BukkaPay-Backend` → api.bukkapay.com | `.github/workflows/deploy-backend.yml` (`railway up`) **after CI passes** | `backend/`, `backend/railway.json` |
| Worker (arq: crons, outbox, Paynow polling…) | Railway service `worker` | same workflow | `backend/railway.worker.json` |
| Database | Supabase Postgres (pooler 6543) | migrations run by Railway pre-deploy `alembic upgrade head` (`railway.json`) | `backend/alembic/versions` |
| Redis | Railway | — | `REDIS_URL` |
| Website www.bukkapay.com, merchant.bukkapay.com | Vercel | `.github/workflows/deploy-web.yml` (typecheck + `vercel build` + smoke test) | `apps/website`, `apps/merchant` |
| Customer web app.bukkapay.com | Vercel | `.github/workflows/deploy-frontend-web.yml` (Expo web export) | `apps/customer` |
| Pay page pay.bukkapay.com | Vercel | Vercel Git integration (main) | `apps/pay` |
| POS Developer Portal developers.bukkapay.com | Vercel project `bukkapay-pos-portal` | Vercel Git integration (main) | `apps/pos-portal` |
| Admin admin.bukkapay.com, Boardroom board.bukkapay.com | Vercel | Vercel Git integration (main) | `apps/admin/artifacts/bukkapay-admin` |
| Mobile apps | App/Play stores | EAS (manual) | `apps/customer` |

## Pipeline (main)

1. Push to `main` → **CI and security hardening**: ruff, mypy ratchet, full backend suite on Postgres 16 + Redis
   (ends with whole-ledger invariants), frontend↔API contract, typecheck + production build of all five apps,
   Trivy dependency scan, gitleaks secret scan.
2. CI green → **Deploy backend to Railway** deploys that exact commit (skips if `backend/` unchanged since the
   last successful deploy), runs migrations, then checks `https://api.bukkapay.com/healthz`.
3. CI red → no backend deploy. Emergency: run the deploy workflow manually (workflow_dispatch) — deliberate.

## Migrations

Additive only; each ends with `op.execute(rls.ENABLE)`; data inserts guarded by `NOT EXISTS`. Before pushing:
build the schema from the models, stamp the previous revision, run upgrade → downgrade → upgrade and diff
against the models (procedure in `docs/qa/BUKKAPAY_DATABASE_AUDIT.md`). Never edit an applied migration.

## Configuration

- Backend env: `backend/.env.example` (names only). Production refuses unsafe settings (sandbox payment modes,
  Paynow test mode, missing storage).
- Frontends: only public values (`NEXT_PUBLIC_*`, `EXPO_PUBLIC_*`, `VITE_*`): API URL, site URLs, OAuth client
  IDs. Never put a secret in these.
- Secrets live in Railway / Vercel / GitHub Actions secrets, never in the repo (gitleaks enforces).

## After a deploy — smoke checks

```
curl -s -o /dev/null -w "%{http_code}\n" https://api.bukkapay.com/healthz          # 200
curl -sI https://merchant.bukkapay.com | grep -i content-security-policy             # present
DATABASE_URL=<read-only> python backend/scripts/check_ledger_invariants.py           # ALL HOLD
```

## Rollback

API/worker: redeploy the previous successful commit from Railway's deployment list (or workflow_dispatch on
that ref). Migrations are additive, so the previous code runs on the newer schema; only run `alembic downgrade`
with the owner's approval. Vercel: "Promote" the previous deployment.

## Railway service settings (Config as Code ends 2027-01-01)

Railway stops reading `backend/railway.json` and `backend/railway.worker.json` on **2027-01-01**. After that, each
service deploys with the settings stored on the service itself, so those must match the files:

| Setting | API (`BukkaPay-Backend`) | Worker (`worker`) |
|---|---|---|
| Builder | Dockerfile (`Dockerfile`), root directory `backend` | same |
| Build command | none (the Dockerfile builds) | none |
| Start command | `sh -c "uvicorn server:app --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-4}"` | `arq worker.WorkerSettings` |
| Pre-deploy | `sh -c "alembic upgrade head && python -m app.launch sync"` | none |
| Health check | `/healthz`, 120 s | none |
| Restart | on failure, 3 retries | same |
| Replicas | 1 in `europe-west4-drams3a` | same |
| Sleep when idle | on (as deployed today) | on |

As of 2026-12-08 the stored settings did **not** match (Railpack builder, `npm` build/start, no pre-deploy, no health
check); deploys were only correct because the JSON files are still read. Fix the stored settings (Railway → service →
Settings, or the API) before 2027-01-01, then remove the JSON files. Railway's `railway config migrate` generator copies
the wrong stored values and skips the worker, and its `.railway/railway.ts` format documents no Dockerfile builder, so it
isn't used here.
