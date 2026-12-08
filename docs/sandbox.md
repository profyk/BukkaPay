# BukkaPay developer sandbox

A separate BukkaPay for integration teams: its own API, worker, database and Redis, **test money only**. Nothing in
the sandbox reaches a bank, card network, mobile-money operator, KYC provider or SMS gateway, and nothing is shared
with production (accounts, keys, balances, data).

| | Production | Sandbox |
|---|---|---|
| API | https://api.bukkapay.com | https://sandbox-api.bukkapay.com |
| Customer app (web) | https://app.bukkapay.com | https://sandbox.bukkapay.com (sandbox banner) |
| Developer portal | https://developers.bukkapay.com (Production) | same site, **Sandbox** switch |
| Railway | environment `production` | environment `sandbox` (services `sandbox-api`, `sandbox-worker`, Postgres, Redis) |

## What's different (`ENV=sandbox`, `app/core/sandbox.py`)

- **Codes**: email and SMS one-time codes are never sent; the code is always `000000`.
- **Business verification**: the owner verifies a test business instantly (`POST /api/sandbox/merchants/{id}/verify`,
  "Verify instantly" in the portal). No documents.
- **POS Connect**: applying activates the integration at once. Test API keys (`mode = test`) work; the simulator in the
  portal drives them.
- **Test money**: Add money → any amount → "Simulate paid" (mock Yellow Card rail, `POST /api/dev/yellowcard/simulate`),
  posted through the normal ledger.
  Each deploy's launch sync opens the mock rail in every open country (`sandbox.open_mock_rails`; never a real
  provider, never outside the sandbox).
- **Everything else is production's rules**: secrets required, admin MFA, danger code, admin origin checks, trusted
  hosts, CORS allow-list, PINs, ledger, limits.
- **Never live**: the API refuses to start in the sandbox with a live provider configured (`Settings.sandbox_never_live`:
  Yellow Card / Rain / Paymentology / Onafriq / Zim mobile money in production mode, Paynow or card top-ups live, a live
  acquirer, Stitch wallet rails, Smile ID outside its sandbox, BulkSMS credentials).
- Uploads stay in the sandbox database (no file storage). Users are told not to upload real documents.

Every sandbox route answers 404 outside the sandbox, and the fixed code means nothing anywhere else
(`tests/test_sandbox.py`).

## Database

The Alembic chain can't be replayed onto an empty database, so the sandbox's pre-deploy command first runs
`python -m app.db.bootstrap`: on an empty database it builds the schema from the models, loads the reference data,
installs RLS and the database guards (the same build the test suite uses) and stamps the Alembic head. On every later
deploy it does nothing and `alembic upgrade head` applies new migrations as in production. It refuses to run in
production.

## Railway settings (environment `sandbox`)

| Setting | `sandbox-api` | `sandbox-worker` |
|---|---|---|
| Source | `profyk/BukkaPay`, branch `main`, root `backend`, Dockerfile | same |
| Start | `sh -c "uvicorn server:app --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-2}"` | `arq worker.WorkerSettings` |
| Pre-deploy | `sh -c "python -m app.db.bootstrap && alembic upgrade head && python -m app.launch sync"` | none |
| Health check | `/healthz` | none |
| Domain | sandbox-api.bukkapay.com | — |

Variables (sandbox values only — never copy production secrets): `ENV=sandbox`, `DATABASE_URL` and `REDIS_URL`
(references to the sandbox Postgres and Redis), fresh `SECRET_KEY`, `ADMIN_API_KEY`, `CARD_DATA_KEY`,
`DATA_ENCRYPTION_KEYS`, `OWNER_EMAIL`, `ALLOWED_ORIGINS=https://developers.bukkapay.com,https://sandbox.bukkapay.com`,
`TRUSTED_HOSTS=sandbox-api.bukkapay.com,…`, `API_BASE_URL`, `APP_URL`. No provider credentials.

Production's environment is never duplicated into the sandbox: a duplicate would copy production's database URL and
secrets.

## Front ends

- Portal (`bukkapay-pos-portal`): `NEXT_PUBLIC_SANDBOX_API_URL=https://sandbox-api.bukkapay.com`,
  `NEXT_PUBLIC_SANDBOX_APP_URL=https://sandbox.bukkapay.com`. Sandbox sign-up at `/signup` (sandbox only).
- Customer app sandbox build (Vercel project `bukkapay-sandbox-app`, root `apps/customer`):
  `EXPO_PUBLIC_API_URL=https://sandbox-api.bukkapay.com`, `EXPO_PUBLIC_SANDBOX=1`,
  `EXPO_PUBLIC_APP_URL=https://sandbox.bukkapay.com`. Shows the sandbox banner and the "Simulate paid" buttons.

## A first sandbox payment

1. Portal → Sandbox → create a sandbox account (code `000000`) → create a test business → Verify instantly.
2. Overview → Activate POS Connect. Stores & tills → add `JHB-001` / `TILL-07`. Credentials → create a test key.
3. sandbox.bukkapay.com → create a customer account (code `000000`), set a PIN, Add money → Simulate paid.
4. Portal → POS simulator → paste the test key → Charge → scan the QR with the sandbox app (or "pay it in the sandbox
   app here") → approve with the PIN → the till shows PAID and the webhook is delivered.
