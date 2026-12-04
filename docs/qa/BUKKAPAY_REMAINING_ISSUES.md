# Remaining issues and external dependencies (checkpoint 1, 2026-12-05)

Nothing here is hidden behind a mock or a skipped test. Each item says what is needed to close it.

## Needs credentials, access or an owner decision

| # | Item | Why it's open | Needed |
|---|---|---|---|
| R1 | Real provider sandbox runs: Yellow Card, Rain, Paynow (test mode), BulkSMS, Resend | Tests use signed fakes written from the providers' docs | Sandbox credentials as CI secrets |
| R2 | Production database checks (invariants, orphans, slow queries, RLS as deployed) | No production access from this environment | Read-only DB user → `backend/scripts/check_ledger_invariants.py` |
| R3 | Supabase project settings (auth, storage bucket privacy, API exposure) | Dashboard access | Owner review, or a service token for read-only checks |
| R4 | Paynow live | Built, off by default | Owner steps in `docs/ecosystem/zimbabwe-psp-onboarding.md` |
| R5 | Rain recurring card charges | Unconfirmed by Rain | Written confirmation from Rain |
| R6 | Railway Git integration | If Railway also auto-deploys from GitHub, the new CI gate on `deploy-backend.yml` can be bypassed | Owner: confirm Railway deploys only through the workflow (`railway up`) |
| R7 | Penetration test / DAST | Not run against a live target | A staging environment and written authorisation |

## Engineering backlog (no external blocker)

| # | P | Item | Plan |
|---|---|---|---|
| E1 | P1 | **No frontend automated tests** (customer, merchant, admin, website, pay). Only typecheck, build and the API-contract gate. | Playwright E2E for pay, merchant, admin against a local API in CI; Maestro flows for the Expo app |
| E2 | P2 | Manual click-through of every screen not performed (≈1,880 interactive handlers) | Covered progressively by E1; meanwhile static scans pass (no dead handlers, no placeholder data, all API calls exist) |
| E3 | P2 | 330 endpoint-methods never called by a backend test (Boardroom 45, merchant platform 37, admin network 21…) | Add tests area by area, money-moving routes first |
| E4 | P2 | 478 mypy findings (240 possible `None` dereferences) | Ratchet in CI; burn down in `app/payments`, `app/ledger`, `app/commerce` first |
| E5 | P3 | Admin panel sends no idempotency keys | Per-action keys in the admin `useAction` helper (reset on danger-code retry) |
| E6 | P3 | Board document uploads accept broad file types (board members only, audited, hashed) | Add content sniffing per allowed type |
| E7 | P3 | Retired Stitch endpoints still mounted (refuse when unconfigured) | Remove after confirming no live links use them |
| E8 | P3 | `account_fee_charges` unused | Remove or implement with the owner's pricing decision |
| E9 | P3 | Verify Google/Apple sign-in on merchant.bukkapay.com under the new CSP | One manual sign-in after deploy |
| E10 | P3 | Customer app native builds (iOS/Android) not built in this audit | EAS build in CI or before store release |
| E11 | P3 | No load testing | k6/Locust against staging for transfers, link payments, webhooks |
| E12 | P3 | `business.bukkapay.com` returns 404 (unused) | Remove the DNS record or redirect |

## Features that could not be independently verified end to end

Deposits and withdrawals through real rails, card spend through Rain, Paynow live payments, SMS delivery,
e-mail delivery, push notifications on devices, Google/Apple sign-in on devices. Each is covered by backend
tests with provider fakes and needs R1/R3 or a device to verify for real.
