# BukkaPay — complete QA report (checkpoint 1, 2026-12-04 → 05)

The audit is tracked in [QA_PROGRESS.md](QA_PROGRESS.md); this is the summary of checkpoint 1. Every number
below comes from a command that was run; anything not executed is listed as such.

## Headline numbers

| Measure | Value |
|---|---|
| Applications inspected | 7 deployables: API, worker, customer app (Expo: iOS/Android/web), merchant dashboard, website, pay page, admin console + Boardroom |
| Screens / routes inventoried | customer 61 route files (53 page components) · merchant 24 pages · website 21 · pay 3 · admin 59 routes · Boardroom 8 routes — **≈176** |
| Interactive handlers identified | ≈1,880 (`onPress/onClick/onSubmit/onChange…`: customer 740, admin + Boardroom 818, merchant 289, pay 33, website 1) |
| Interactive elements exercised | All 477 API call sites behind them checked against the backend (0 broken); static scan of all handlers for dead/placeholder/fake-data behaviour (0 defects); merchant login/signup rendered in a browser. **Manual click-through of each element: not performed.** |
| API endpoints | 725 endpoint-methods inventoried and auth-classified; 90 public reviewed one by one; 393 called directly by tests (lower bound) |
| Database | 159 tables, 67 migrations, 18 triggers, 280 FKs, 174 checks |
| Automated tests executed | **515 backend tests — 515 passed, 0 failed** (fresh DB) + 112 money tests re-run with new indexes — all passed |
| Bugs identified / fixed | **10 / 10** (1 P1 product, 1 P1 CI, 1 P1 deploy-blocker, 4 P2, 3 P3) — [BUGS_AND_FIXES](BUKKAPAY_BUGS_AND_FIXES.md) |
| Security weaknesses identified / resolved | 7 / 7 (double-submit payments, upload type spoofing, missing CSP ×2, missing rate limits, lost forged-webhook audit, deploy not gated on CI) — security audit (kept privately, not in the public repo) |
| Performance findings | 10 unindexed lookup FKs → indexed (migration 0067) |
| New quality gates | ledger invariants, API contract, mypy ratchet, CI-gated backend deploy + health check |
| Production build status | all five frontends build (CI); backend deployed and healthy |
| Outstanding issues | [REMAINING_ISSUES](BUKKAPAY_REMAINING_ISSUES.md): 7 external, 12 engineering |

## What was done, phase by phase

1. **Discovery** — route inventory from the live FastAPI app (lazy routers walked), table/trigger/index counts
   from Postgres, screen and handler counts from the repo, deploy map from workflows and Railway configs.
2–5. **UI / customer / merchant / admin** — contract gate (477 call sites), dead-handler / placeholder /
   fabricated-data scans (clean), admin 500s found and fixed (account fees, KYB rejection), merchant production
   build rendered headless. Device and click-through testing is the main remaining gap.
6. **Ledger** — 13 invariants over every tested money flow: all hold; now a permanent test and a read-only
   production checker.
7. **Providers & webhooks** — every webhook verified to check signatures; provider map documented; Paynow pay-page
   double-submit fixed; real sandboxes blocked on credentials.
8. **Security** — authN/authZ inventory, IDOR scans (161 customer + 81 merchant handlers), secrets scan, RLS
   design, CORS/headers on production, uploads, rate limits.
9. **API** — inventory, coverage, validation and error-handling fixes.
10. **Database** — counts, constraints, FK index audit, migration rehearsals, a deploy-breaking migration bug
    caught earlier.
11. **Frontend UX/perf** — CSP only so far (todo).
12. **Automated testing** — +5 tests and 3 gates; frontend tests remain the biggest gap.
13. **Error handling** — two unhandled 500s fixed; 478 type findings ratcheted.
14–15. **Deployment & CI** — backend deploy now waits for green CI and checks health; mypy now blocking (ratchet);
    a YAML error in my own CI change was caught before pushing.
16. **Fixes** — all findings fixed with tests.
17. **Verification** — fresh full run (515/515), gates, typechecks, rehearsals, production smoke.
18. **Deliverables** — the ten reports in `docs/qa/`.

## Features not independently verified

Real-rail deposits/withdrawals, Rain card spend, Paynow live, SMS/e-mail/push delivery, social sign-in on
devices, mobile builds. See [REMAINING_ISSUES](BUKKAPAY_REMAINING_ISSUES.md).
