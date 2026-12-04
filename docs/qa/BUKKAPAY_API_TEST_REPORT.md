# API test report (checkpoint 1, 2026-12-04/05)

## Inventory (generated from the running FastAPI app, not the docs)

| | Count |
|---|---|
| Endpoint-methods | **725** (POST 326 · GET 303 · PATCH 53 · DELETE 27 · PUT 16) on 641 paths (`/api/v1/*` aliases `/api/*`) |
| With an auth dependency (customer token, admin session + permission, merchant API key, board session) | 635 |
| Public by design — reviewed one by one | 90: sign-in/OTP/reset/passkey (14), webhooks (20), public pay/claim/link/contribution pages (≈25), public catalogue (countries, currencies, corridors, site, legal, plans), board/admin invitation acceptance, health |
| Carrying an explicit rate limit | 105 (plus sign-in/OTP/PIN limits inside services); 6 added in this audit |
| Admin endpoints needing the danger code | listed in `backend/app/governance/danger.py` (`DANGEROUS`) |

Largest areas: Boardroom 105 · merchant platform 84 · admin network 32 · auth 25 · payment links 16 · issued
cards 15 · wallet 12 · merchant API 12 · marketplace 12 · public 12.

## Contract between apps and API (executed)

`backend/scripts/check_frontend_contract.py` — **477 API call sites** in customer, merchant, admin, website and
pay apps; **0 calls to non-existent paths** (4 dynamic ones verified by hand, now encoded). Runs in CI.

## Endpoint coverage by automated tests

The backend suite drives the API over HTTP (httpx ASGI client, real Postgres + Redis). A static match of test
request paths against the route table gives **393 of 723 endpoint-methods (54 %) called directly by tests** — a
lower bound (paths built inside helpers aren't counted). Areas with the most endpoints never called by a test:

| Area | Untested endpoint-methods |
|---|---|
| `/api/board` (Boardroom) | 45 |
| `/api/merchants` (merchant platform) | 37 |
| `/api/admin/network` | 21 |
| `/api/payment-links` | 10 |
| `/api/admin/merchant-plans` | 9 |
| `/api/webauthn`, `/api/admin/travel`, `/api/admin/marketplace` | 7 each |

## Behaviour verified by tests (examples, all executed in the full run)

- Auth: wrong password, unverified e-mail, expired/revoked sessions, biometric device secrets, PIN lockout.
- Authorisation: cross-user and cross-merchant access refused (404/403), admin permission matrix, owner-only.
- Validation: sub-cent amounts, bad phone numbers, bad base64/file types, missing KYB rejection reason (400).
- Idempotency: replay on same key, 409 while in flight, 422 on different body; pay-page double tap.
- Webhooks: forged → 401 (+ record), duplicate → "duplicate", amount mismatch → review.
- Provider failures: payout refused → wallet restored; timeout → pending, not lost; Paynow errors surfaced.

## Results

| Run | Result |
|---|---|
| Full suite, fresh DB (2026-12-05) | see [TEST_COVERAGE](BUKKAPAY_TEST_COVERAGE.md) |
| Targeted runs after each fix | all passed (listed per fix in [BUGS_AND_FIXES](BUKKAPAY_BUGS_AND_FIXES.md)) |

## Not done

- Load/performance testing of the API (none in repo).
- Tests for the 330 endpoint-methods not called by any test (biggest: Boardroom, merchant platform admin
  network). Next checkpoint: start with money-moving merchant routes.
