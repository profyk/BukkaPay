# BukkaPay E2E tests (Playwright)

The real web apps — **pay** (pay.bukkapay.com), **merchant** (merchant.bukkapay.com) and **website**
(www.bukkapay.com) — as production builds, driven in Chromium against the **real FastAPI app** on a throwaway
Postgres database. Nothing reaches a real provider or production:

| Real | Replaced by `fake-providers.mjs` |
|---|---|
| API, ledger, database, Redis, webhooks, idempotency, rate limits | Paynow (signed exactly like Paynow; posts status updates to the API's webhook) |
| Card checkout through the acquirer **sandbox** (dev-only) | Supabase e-mail codes (tests read the code from the fake) |

## What's covered (44 tests)

| File | Scenarios |
|---|---|
| `tests/e2e/smoke.spec.ts` | All 21 website pages load with no console/page errors or broken assets; header navigation; old-path redirects; merchant sign-in / sign-up pages (country list from the API); pay page "link not found" and 404 |
| `tests/e2e/merchant-auth.spec.ts` | Sign-up → e-mail code → signed in; session survives reload; sign-out; protected routes redirect to sign-in; wrong password; validation (weak password, bad e-mail, terms); duplicate e-mail |
| `tests/e2e/merchant-business.spec.ts` | Register a business; individual-seller verification refused with a clear message; KYB pending → approved (admin API); checkout link: invalid amount refused, create, open on the pay page, cancel; transactions empty state |
| `tests/e2e/payments.spec.ts` | Zimbabwe contribution via **EcoCash/Paynow**: "where your money lands", paid → credited to the organiser's wallet; cancelled; refused ("Insufficient balance"); validation never reaches Paynow; **double tap starts exactly one payment**. Card checkout (sandbox): paid → link marked paid; declined → nothing taken |

Every test fails automatically on an uncaught page error, a console error, a 5xx from our servers or a missing
asset (`tests/e2e/support/fixtures.ts`), unless the test expects it.

## Run locally

Prerequisites: Postgres with a database whose name **ends in `_e2e`** (it is wiped every run), Redis, the
backend virtualenv (`backend/.venv`), and the apps' `node_modules`.

```bash
createdb bukkapay_e2e                       # once (default URL: postgresql://bukkapay@localhost:55432/bukkapay_e2e)
cd e2e
npm ci && npx playwright install chromium   # once
npm run build:apps                          # after app changes: builds pay, merchant, website against the local API
npm run test:e2e                            # starts fake providers, API, pay, merchant, website; runs headless
npm run test:e2e:report                     # open the HTML report (traces, screenshots, videos of failures)
```

Override with `E2E_DATABASE_URL`, `E2E_REDIS_URL`, `E2E_PYTHON`. Ports: API 5055, fake providers 4010,
merchant 3001, website 3002, pay 3003.

## Safety rails

`backend/scripts/e2e_server.py` refuses to start when `ENV=production`, when the database name doesn't end in
`_e2e`, when the Redis URL has no database number (it is flushed), when Paynow/Supabase URLs aren't local, or
when a `.env` file is in the working directory (so a developer's real keys can never load). The API ignores
`PAYNOW_API_BASE` in production.

## Not covered here

Admin console (sign-in is owner-only + MFA; admin actions are exercised through the API with the E2E master
key), Boardroom, the Expo customer app (needs Maestro/Detox), and real provider sandboxes (credentials).
