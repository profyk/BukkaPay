# BukkaPay QA programme — progress and checkpoints

Persistent tracker for the "complete system QA" mission (started 2026-12-04). Each session continues from the
last checkpoint. Status words: **done** (executed, evidence recorded), **partial** (some of it executed),
**blocked** (needs access / credentials / a decision), **todo**.

## Checkpoint 1 — 2026-12-04

| Phase | Status | Evidence / where |
|---|---|---|
| 1 Discovery & inventory | done | [BUKKAPAY_COMPLETE_QA_REPORT.md](BUKKAPAY_COMPLETE_QA_REPORT.md) §Inventory |
| 2 Every UI element | partial | Automated: contract check of all 477 API call sites, dead-handler / placeholder / fake-data scan of ~1,880 handlers, headless render of merchant login + signup, production smoke of 7 domains. **Not done: manual click-through of every screen.** |
| 3 Customer app | partial | Backend flows covered by the 515-test suite; app typecheck + build in CI; no device/E2E run |
| 4 Merchant app | partial | Build + headless render + CSP verified; membership checks on all 81 merchant routes; no E2E |
| 5 Admin | partial | All admin routes behind `admin_auth` + permission; danger-code list; 2 admin 500s fixed; no E2E |
| 6 Ledger | done | 13 whole-ledger invariants now a permanent test ([PAYMENT_AND_LEDGER](BUKKAPAY_PAYMENT_AND_LEDGER_AUDIT.md)) |
| 7 Providers & webhooks | partial | Every webhook verified to check signatures; fakes/sandboxes only — **real provider sandboxes blocked on credentials** |
| 8 Security | partial | See security audit (kept privately, not in the public repo); production Supabase not inspected directly (no access) |
| 9 API | partial | 725 endpoint-methods inventoried and auth-classified; 108 public ones reviewed one by one |
| 10 Database | partial | 159 tables; migrations rehearsed 0063–0066; RLS deny-by-default test; prod DB not accessed |
| 11 Frontend UX/perf | todo | Not started beyond CSP/headers |
| 12 Automated testing | partial | +5 backend tests, 3 new CI gates; **frontends still have no unit/E2E tests** |
| 13 Error handling | partial | 2 unhandled 500s found by type analysis and fixed; 478 type findings ratcheted |
| 14 Deployment | partial | Railway deploys + CI green on main; production domains/headers checked |
| 15 CI gates | done | mypy ratchet (was non-blocking), API-contract gate, ledger-invariant test |
| 16 Fixes | done for findings so far | [BUGS_AND_FIXES](BUKKAPAY_BUGS_AND_FIXES.md) |
| 17 Final verification | partial | Full backend suite on a fresh DB + gates; UI re-test todo |
| 18 Deliverables | done (this checkpoint) | the 10 reports in this folder |

## Checkpoint 2 — 2026-12-05

- **E2E (Playwright)**: `e2e/` — 44 tests (smoke 27, merchant auth 5, merchant business 5, payments 7) against the
  real API + Postgres with a fake Paynow/Supabase; all passing in one run (12.8 min locally); CI workflow
  `.github/workflows/e2e.yml`.
- **Provider scenarios** (backend, 80 tests across the provider suites, all passing): Rain sandbox cards;
  Yellow Card incl. new unreachable/no-answer tests; corridor failover from Yellow Card to an ordinary PSP and
  "no rail can carry it" → sender keeps the money; Zimbabwe via Onafriq fails closed; bank custodian proof of reserve.
- Fixes #13 (P0 Yellow Card network failures), #14, #15 — see BUGS_AND_FIXES.

## Next session — start here

1. ~~Playwright E2E for pay and merchant~~ done (checkpoint 2). Next: admin console E2E (needs a test-only
   owner identity), merchant settings/staff/payouts screens.
2. Maestro (or Detox) flows for the Expo app: sign-up → OTP → top-up → send → receipt.
3. Burn down the mypy baseline in money paths first (`app/payments`, `app/ledger`, `app/commerce`).
4. Provider sandboxes once credentials exist: Yellow Card, Rain, Paynow (test mode), BulkSMS.
5. Re-check Google/Apple sign-in on merchant.bukkapay.com under the new CSP.
