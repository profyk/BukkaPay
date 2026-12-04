# Security audit (checkpoint 1, 2026-12-04)

Method: automated inventories over the code (all 725 endpoint-methods), targeted code review, live checks of
production headers/CORS (read-only requests), the backend suite (security tests included) and CI scanners.
Nothing was attacked in production; no production data or money was touched.

## Results by area

| Area | Result | Evidence |
|---|---|---|
| Authentication on API routes | 617 of 725 endpoint-methods carry an auth dependency (customer token, admin session + permission, merchant API key, board session). The other 108 were reviewed **one by one**: sign-in/OTP/reset, webhooks, public pay/claim/link pages, public catalogue data, health. None should be authenticated. | Route inventory script (scratch), list in [API report](BUKKAPAY_API_TEST_REPORT.md) |
| Broken object-level authorisation (IDOR) | 161 customer handlers taking a resource id were scanned for an ownership check; 2 flagged, both fine (claim looked up by owner; departures are a public timetable). All 81 `/merchants/{merchant_id}/…` handlers enforce membership + role. | Scans; existing cross-user tests in the suite |
| Admin | All `/api/admin/*` behind `admin_auth` + `require(permission)`; sole super admin; MFA (TOTP) — enrolment refuses to replace an enabled factor; destructive actions need the danger code + reason (`app/governance/danger.py`); maker-checker on money adjustments. Rate limit added to MFA setup/confirm. | Code review; `tests/test_admin*.py` |
| Webhooks | Every inbound webhook verifies its signature before acting: Yellow Card, card issuers / Rain (HMAC), acquirer, payout rails, bank partner, support e-mail, generic providers (timestamped HMAC), BulkSMS (secret path, constant-time compare), Paynow (SHA-512 hash + poll confirmation). Duplicate events are stored once (`provider_webhooks` unique event id). Forged attempts are now kept for monitoring (fix #6). | Handler review table below |
| Secrets | No secrets in tracked files; `.env.example` files hold placeholders; frontends only receive public values (API URLs, OAuth client IDs); the Supabase service-role key is used only by the backend. gitleaks + Trivy run in CI. | Repo-wide regex scan; CI |
| Supabase RLS | Deny-by-default: RLS enabled on **every** table, no policies, all grants revoked from `anon`/`authenticated` (no client reads Supabase directly; everything goes through the API). Event trigger + per-migration `rls.ENABLE`. | `app/db/rls.py`, `tests/test_rls.py` (every table; anon can't read) |
| Supabase Storage | Private `documents` bucket, `storage://` references only, admins view via short-lived signed URLs; production refuses to run without storage. **Now** checks real file contents (fix #4). | `app/api/upload.py`, `tests/test_upload.py` |
| CORS | Production API returns no `Access-Control-Allow-Origin` for a foreign origin; allows the BukkaPay apps. | `curl -H "Origin: https://evil.example" …` |
| Security headers | HSTS, X-Frame-Options/frame-ancestors, nosniff, Referrer-Policy on all 7 production hosts; CSP on app, pay, admin, board, API — **added** to merchant and website (fix #5). | Header check; headless render with 0 CSP violations |
| Rate limiting / brute force | Sign-in, OTP, PIN (lockout in Redis), danger code, public pay endpoints rate-limited; gaps closed (fix #7). | Route inventory |
| Idempotency / replay | Every mutating request with an `Idempotency-Key` is replayed, not re-run; customer and merchant apps send keys; pay page now does (fix #1). Ledger has its own DB-level guard. | `app/core/idempotency_mw.py`, tests |
| Injection | SQLAlchemy parameters throughout; raw `text()` SQL uses bound parameters (reviewed in migrations and services touched). | Review (not exhaustive) |
| Dependencies | Trivy filesystem scan passes in CI (`Dependency security scan: success` on `3f7a323`). | CI |

## Webhook handlers reviewed

| Path | Verification |
|---|---|
| `/api/webhooks/yellowcard` | provider signature → 401 |
| `/webhooks/card/{auth,settle,reverse}`, `/webhooks/rain/*`, `/api/card-issuer/{code}/*` | issuer HMAC of raw body → 401; settle/reverse once per `eventId` |
| `/api/webhooks/acquirer` | signature → 401 |
| `/api/webhooks/payouts/{rail}` | rail signature → 401 |
| `/api/bank-partner/webhook` | signature → 401 |
| `/api/webhooks/support-email` | HMAC, constant-time |
| `/api/webhooks/{provider}` | timestamped HMAC; unknown provider 404; forged → 401 (+ record) |
| `/api/webhooks/bulksms/{secret}` | secret path, constant-time |
| `/api/webhooks/paynow` | Paynow SHA-512 hash; then confirmed by polling the stored pollurl |

## Open items (see [REMAINING_ISSUES](BUKKAPAY_REMAINING_ISSUES.md))

- Production Supabase project (policies, storage bucket settings, auth settings) not inspected directly — no
  access from this environment; verified through migrations and tests only.
- No dynamic scanning (DAST) or penetration test against a staging environment yet.
- Board document uploads accept more types (board members only, audited, hashed) — content checks not added.
- Admin panel requests carry no idempotency keys (mitigated by danger code, maker-checker, disabled buttons).
