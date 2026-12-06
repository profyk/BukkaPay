# Bugs found and fixed (QA checkpoint 1, 2026-12-04)

Priority: P0 money loss / compromise / outage · P1 payments, auth, wallets · P2 significant failure ·
P3 minor. Each fix has a regression test or gate unless stated.

| # | P | Area | Defect (how found) | Root cause | Fix | Verified by |
|---|---|---|---|---|---|---|
| 1 | P1 | Pay page (pay.bukkapay.com) | A double tap / repeated submit on "Pay" could start two Paynow, card or bank payments (two EcoCash prompts, two charges) — audit of which clients send idempotency keys | The public pay app sent no `Idempotency-Key`; the API's idempotency layer only works when a key is sent | One key per payment attempt (reused on repeats, reset after an error or "Try again") in `apps/pay/lib/api.ts` + `app/[linkId]/page.tsx` | `tests/test_paynow.py::test_double_tap_on_the_pay_page_starts_one_payment` (replayed, Paynow called once) |
| 2 | P2 | Admin → Revenue → account fees | `GET /api/admin/account-fees` returned **500** whenever no period was given (mypy `attr-defined`) | Called `pricing.period_of`, a function that never existed | Current month computed inline (`YYYY-MM`) — `backend/app/api/admin/revenue.py` | `tests/test_business_registration.py::test_admin_account_fees_defaults_to_this_month` |
| 3 | P2 | Admin → Business verification | Rejecting a business without a reason returned **500** after changing the merchant, and the business wasn't notified (mypy `operator`) | Notification text did `str + None` | Reason (≥5 chars) required when rejecting, checked before any change — `backend/app/api/admin/network.py` | `test_kyb_rejection_needs_a_reason` |
| 4 | P2 | Uploads (KYC/KYB/avatars/invoices) | The declared file type was trusted: an HTML page or script could be stored labelled `image/png` (review of `/api/upload`) | Only the client-supplied MIME type was checked | Magic-byte check per type (JPEG/PNG/WebP/PDF) + rate limit 30/h — `backend/app/api/upload.py` | `tests/test_upload.py` (new: auth, allow-list, spoofed type, bad base64, size cap) |
| 5 | P2 | Merchant dashboard, website | No Content-Security-Policy (production header check) | Not configured in those two Next apps (pay/app/admin/board had one) | CSP in `apps/merchant/next.config.mjs` and `apps/website/next.config.mjs` (scripts self + Google/Apple sign-in only, data only to the API, no framing) | Production build of merchant served locally; `/login` and `/signup` rendered in headless Chromium with **0 CSP violations** |
| 6 | P3 | Generic provider webhooks | Forged (bad-signature) webhook attempts were meant to be recorded for monitoring but vanished | The record was added to the request's session, which the 401 rolled back | Recorded in its own session — `backend/app/network/webhooks.py` | `tests/test_network.py::test_forged_webhook_rejected` (now asserts the record) |
| 7 | P3 | Rate limiting | No limit on admin MFA setup/confirm, public bank-pay start/verify, contribution EFT start, uploads (route inventory) | — | Limits added (`admin-mfa` 10/15 min, `link-bank` 20–60/10 min, `contribute-eft` 20/10 min, `upload` 30/h) | Import + route build; full suite |
| 8 | P3 | Config | `YELLOWCARD_API_KEY/SECRET` declared twice in settings (mypy `no-redef`) | Copy left behind | Duplicate removed (same env names, no behaviour change) | Full suite |
| 9 | P1 (CI) | GitHub Actions | CI failed on `3f7a323`: gitleaks flagged Paynow's **public documentation example key** used as a hash test vector | Generic-key rule | Inline `gitleaks:allow` with the reason on that one line (rules not weakened) | Next CI run |
| 10 | P1 (deploy) | Migration 0063 (found earlier the same day) | Fee-default insert would have failed the production deploy (`numeric` vs `varchar`) | Untyped bind parameter | `CAST(:pct AS numeric)`; migration rehearsed | Rehearsal: upgrade → downgrade → upgrade, schema diff identical |

| 11 | P1 (process) | Backend deploy pipeline | `3f7a323` deployed to production while CI was red — the deploy workflow didn't wait for CI | Separate `push` trigger | `deploy-backend.yml` now runs on `workflow_run` of CI, only on success, deploys that exact commit, skips when `backend/` is unchanged, then health-checks `/healthz` | YAML validated; first gated run on this push |
| 12 | P2 (perf) | Database | 10 foreign keys used for lookups (a wallet's transfers, card holds, payouts, top-ups, withdrawals, orders, disputes) had no index | Not declared | Migration `0067_fk_lookup_indexes` + `app/models/perf_indexes.py` | Rehearsed up → down → up; 112 money tests with the indexes |

### Checkpoint 2 (2026-12-05): E2E suite and provider scenarios

| # | P | Area | Defect (how found) | Root cause | Fix | Verified by |
|---|---|---|---|---|---|---|
| 13 | **P0** | Yellow Card withdrawals (customer and merchant) | A network failure while sending a withdrawal (connection refused, timeout) raised a raw `httpx` error: the request rolled back, **dropping the hold and the withdrawal record even when Yellow Card may already have paid** (timeout after sending) → money out without a debit; otherwise a 500 | The Yellow Card client caught only its own errors | `app/integrations/yellowcard.py` classifies network failures: not delivered → `YellowCardUnavailable` (release/refuse cleanly); sent without answer → `YellowCardUncertain` (money stays held, withdrawal stays pending until Yellow Card's signed webhook settles it). Customer and merchant withdrawals handle both | `tests/test_yellowcard.py`: unreachable → money returned; no answer → held, then a signed failure webhook returns it; top-up while unreachable → clean 503 |
| 14 | P2 | Paynow status polling | Pending Paynow payments were never confirmed against a non-HTTPS poll URL (found by the E2E suite against the fake Paynow) | `refresh()` checked `startswith("https://")` instead of the Paynow URL rule | Uses `_is_paynow_url()` (Paynow's HTTPS domain; the local fake only outside production) | E2E `payments.spec.ts` (paid / cancelled / double tap) + `test_paynow.py` |
| 15 | P2 | Provider registry | Onafriq listed as `implemented` for payouts/webhooks/reconcile, but its adapter is a stub that refuses every call | Registry not updated with the adapter | Marked `not_implemented` (routing can't pick it as working) | `tests/test_payouts.py::test_zimbabwe_through_onafriq_fails_closed_until_onafriq_is_integrated` |

### Checkpoint 3 (2026-12-06): bulk payouts, admin E2E, every-page crawl

| # | P | Area | Defect (how found) | Root cause | Fix | Verified by |
|---|---|---|---|---|---|---|
| 16 | P2 | Merchant dashboard → Cash agent | "Use my location" did nothing: the browser blocked geolocation (found by the every-button crawler: permissions-policy violation) | `Permissions-Policy: geolocation=()` on every merchant page | `geolocation=(self)` (other sites still blocked) and a clear message when location can't be read | `crawl.spec.ts` merchant `/m/[id]/agent` |
| 17 | P3 | Copy buttons (admin, Boardroom, merchant — 11 places) | "Copy link" threw an unhandled error and gave no feedback when the browser refused clipboard access (found by the crawler in CI's headless Chromium) | `navigator.clipboard.writeText` without handling refusal | `copyText()` helper (Clipboard API → legacy fallback, never throws); admin toasts "Couldn't copy…", merchant `CopyButton` shows "Copied" / "Couldn't copy" | E2E in CI: 149/149 |
| 18 | P3 (test) | E2E RBAC check | The support-admin sidebar check used labels that don't exist ("Fees" vs "Fees & Limits"), so it could never fail | Test bug | Asserts Fees & Limits, Ledger, Admins & Roles hidden and Global Payouts (allowed) shown | E2E |

New feature: **bulk payouts** (migration 0068 `payout_batches`, `payout_batch_items`; `app/payouts/batches.py`; merchant page
`/m/[id]/bulk-payouts`; admin batches view). Each valid CSV row becomes an ordinary merchant global payout, so every
existing control (validation, FX, fees, rail check, screening, limits, review threshold, ledger hold, rail
confirmation) applies per row. Tests: `backend/tests/test_payout_batches.py` (6) and `e2e/tests/e2e/bulk-payouts.spec.ts` (3).

## Quality gates added (prevent regressions)

| Gate | What it stops | File |
|---|---|---|
| Whole-ledger invariants (runs last in the suite) | Any flow that breaks double-entry: unbalanced entries, balance drift, double credits, negative non-negative accounts, >2 dp amounts… (13 checks) | `backend/tests/test_zz_ledger_invariants.py` |
| Frontend ↔ backend API contract | Any app calling an API path that doesn't exist (dead button / broken flow) — 477 call sites in 5 apps | `backend/scripts/check_frontend_contract.py` (CI step) |
| mypy ratchet | Type errors can only go down (was `continue-on-error`) — baseline 478 | `backend/scripts/mypy_ratchet.py`, `backend/mypy-baseline.txt`; mypy pinned 2.4.1 |

## Investigated — not defects

- Empty `onPress={() => {}}` on modal backdrops (3) — intentional: stops a tap from closing an OTP modal.
- `Math.random` in client code — only in idempotency-key generators, not displayed data.
- `/api/dev/payment-links/checkout/{ref}/simulate` is public — refuses in production and outside sandbox mode.
- `business.bukkapay.com` 404 — not referenced anywhere.
- A one-off 62-minute test run — environmental (machine asleep); the same test takes 42 s.
