# Test coverage (checkpoint 1, 2026-12-05)

## Executed in this checkpoint

| Run | Scope | Result |
|---|---|---|
| Full backend suite, fresh Postgres 18 DB, real Redis | 81 test files, ends with whole-ledger invariants | **515 passed, 0 failed** (29 min 28 s) |
| Money suites with migration-0067 indexes in place | ledger, ledger chart/policy/seal, payouts, refunds, commerce, Paynow, network, cards (×4) | **112 passed** |
| Earlier overnight full run | same suite | 512 passed, 2 failed, 1 error — machine slept for ~11 h mid-run; the 3 re-run **passed**; superseded by the clean run above |
| Ledger invariants, read-only script | 13 checks over the test DB | all hold |
| Frontend ↔ API contract | 477 call sites, 5 apps | 0 broken |
| mypy ratchet | `app/` | 478 = baseline |
| ruff | backend | clean |
| TypeScript | customer, pay, merchant, website, admin | 0 errors (admin & customer earlier this checkpoint) |
| Production build | merchant (local), all five apps (CI on `3f7a323`) | success |
| Headless browser | merchant `/login`, `/signup` (production build) | rendered, 0 CSP violations |
| Migration rehearsals | 0063, 0064, 0065, 0066, 0067 | upgrade → downgrade → upgrade clean; schema diffs identical |
| Production smoke (read-only) | 7 hosts, health, headers, CORS | as expected |

## Checkpoint 2 (2026-12-05)

| Run | Scope | Result |
|---|---|---|
| Playwright E2E (`e2e/`) | 44 tests: website (27 smoke), merchant auth (5), merchant business (5), payments — Paynow + card sandbox (7) | **44 passed** in one run (12.8 min) |
| Provider suites | Rain, card routing, Yellow Card (+3 network-failure tests), payouts (+ZW via Onafriq), rails failover (+2), Paynow, bank partner, proof of reserve, merchant payouts, orchestration | **80 passed** |
| Full backend suite, fresh DB | everything incl. the new tests | **522 passed, 0 failed** (31 min 49 s) |

## Checkpoint 3 (2026-12-06)

| Run | Scope | Result |
|---|---|---|
| Playwright E2E in CI (`.github/workflows/e2e.yml`, one uninterrupted run) | smoke 27, merchant auth 5, merchant business 5, payments 7, bulk payouts 3, admin 5, **every-page/every-button crawl 97** | **149 passed, 0 failed** (10.1 min) |
| Backend suite in CI (incl. 6 bulk-payout tests) | everything | passed (CI "Backend quality gates") |
| Payout suites locally, in suite order | global payouts, payout batches, payouts | 23 passed |

## Backend tests by area (test files)

Auth & sessions, OTP (e-mail/SMS), biometric devices, passkeys, PIN · wallets, transfers, beneficiaries,
cross-border, FX (quotes, guard, hedge) · ledger (balance, append-only, seal, chart, policy, invariants) ·
top-ups/withdrawals (Stitch legacy, Yellow Card, Paynow) · payment links, invoices, claims, payment requests,
contributions/campaigns · merchants (registration, KYB, team roles, API keys, webhooks, developer platform,
payouts, plans) · marketplace, subscriptions, refunds · cards (issuing, JIT auth, clearing, disputes, routing) ·
trade/escrow · agents · travel/flights · admin (permissions, controls, danger code, network, revenue, legal, SMS,
support) · Boardroom · RLS · rate limits · idempotency · uploads · features/flags · notifications.

New in this checkpoint: `test_zz_ledger_invariants.py`, `test_upload.py`, KYB-reason + account-fees regressions,
pay-page double-tap, forged-webhook record.

## Gaps (honest)

| Gap | Size | Plan |
|---|---|---|
| Frontend E2E | pay, merchant, website covered (44); none for admin UI, Boardroom, Expo app | Admin E2E; Maestro (Expo) |
| Endpoints never called by a test | ≈330 of 723 endpoint-methods (54 % called — lower bound) | Area by area, money routes first |
| Real provider sandboxes | 0 | Needs credentials |
| Load / performance | 0 | k6 against staging |
| Line coverage % | not measured | add `pytest --cov` to CI (report-only first) |
