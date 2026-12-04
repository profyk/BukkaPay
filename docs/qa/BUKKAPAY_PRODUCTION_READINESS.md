# Production readiness (checkpoint 1, 2026-12-05)

Verdict: **the platform's core is in good shape to run in production for the flows that are switched on, with
two gaps to close before calling it fully production-ready: (1) no automated frontend/E2E tests and (2) no runs
against real provider sandboxes.** Both are listed with owners' actions in
[REMAINING_ISSUES](BUKKAPAY_REMAINING_ISSUES.md).

## Checklist

| Area | Status | Notes |
|---|---|---|
| Backend builds, lints, tests | ✅ | Full suite on a fresh DB — see [TEST_COVERAGE](BUKKAPAY_TEST_COVERAGE.md) |
| Ledger correctness | ✅ | 13 invariants hold over every tested money flow; permanent gate |
| Idempotency / double-submit | ✅ | Middleware + app keys; pay page fixed |
| AuthN/AuthZ | ✅ | 635 protected endpoint-methods; 90 public reviewed; IDOR scans clean |
| Webhook security | ✅ | All signature-checked; duplicates stored once |
| Secrets | ✅ | None in repo; frontends hold public values only; gitleaks in CI |
| RLS / Supabase API exposure | ✅ (by code) | Deny-by-default on all tables; production settings not inspected (R3) |
| Security headers | ✅ | CSP now on all 7 hosts' apps; HSTS, nosniff, frame protection everywhere |
| CORS | ✅ | Foreign origins refused (verified on production) |
| Frontend builds | ✅ | All five build in CI; merchant production build rendered with 0 CSP violations |
| Frontend ↔ API contract | ✅ | 477 call sites, 0 broken; CI gate |
| Frontend automated tests | ❌ | None yet (E1) |
| Provider integrations against real sandboxes | ⚠️ | Fakes only (R1); Paynow, Rain card features off until providers confirm |
| CI gating of production deploys | ✅ (new) | Backend deploys only after CI passes; confirm Railway has no separate Git auto-deploy (R6) |
| Observability | ⚠️ | `/healthz`, structured logs, provider-webhook records; no alerting reviewed in this audit |
| Load / performance | ⚠️ | Lookup indexes added (0067); no load tests (E11) |
| Backups / DR | ⚠️ | Supabase-managed; restore not tested in this audit |

## Production checks performed (read-only)

- 7 production hosts respond (www, app, pay, merchant, admin, board, api); `bukkapay.com` → `www` 308.
- `/healthz` 200; public catalogue endpoints 200.
- Security headers and CORS as above.
- Last backend deploys (`57f3fd6`, `4ebfea6`, `3f7a323`) succeeded; CI green on the first two, red on `3f7a323` only
  for the gitleaks false positive (fixed).
