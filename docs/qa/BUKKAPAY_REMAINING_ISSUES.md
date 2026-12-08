# Remaining issues and external dependencies (checkpoint 1, 2026-12-05)

Nothing here is hidden behind a mock or a skipped test. Each item says what is needed to close it.

## Needs credentials, access or an owner decision

| # | Item | Why it's open | Needed |
|---|---|---|---|
| R1 | Real provider sandbox runs: Yellow Card, Rain, Paynow (test mode), BulkSMS, Resend | Backend tests and the Playwright E2E suite use signed fakes / sandbox modes written from the providers' docs (Rain sandbox issuer, Yellow Card mock + simulated network failures, fake Paynow, acquirer sandbox) | Sandbox credentials as CI secrets; then a scheduled "live sandbox" job |
| R8 | **Onafriq is a stub** (no vendor API docs): payouts, webhooks and statements all refuse. Zimbabwe routed to Onafriq instead of Paynow fails closed (tested); Onafriq has no collections adapter, so it can't replace Paynow for money *in* | Onafriq's API documentation and sandbox credentials |
| R9 | **Partly closed (2026-12-05):** when Yellow Card is down, errors now list the other live providers in the customer's country (card, Stitch, Paynow). **Closed (2026-12-08):** payout quotes fail over to the next rail that can carry the payout (before money moves). **Bank side closed (2026-12-08):** a bank-agnostic sponsor-bank rail pays bank payouts in ISO 20022 files (pain.001 out, pain.002 + camt.053 in), statements feed proof of reserve (`docs/bank-rail.md`); off until `BANK_RAIL_COUNTRIES` is set. The old made-up `bank_partner.py` client is not used. What exists and is tested: corridor failover to a backup PSP (incl. Yellow Card as an unusable main rail), safe handling of Yellow Card being unreachable, and proof-of-reserve against a bank custodian | Owner decision: which PSP + bank partner, their contracts and API docs; then build the failover |
| R2 | Production database checks (invariants, orphans, slow queries, RLS as deployed) | No production access from this environment | Read-only DB user → `backend/scripts/check_ledger_invariants.py` |
| R3 | Supabase project settings (auth, storage bucket privacy, API exposure) | Dashboard access | Owner review, or a service token for read-only checks |
| R4 | Paynow live | Built, off by default | Owner steps in `docs/ecosystem/zimbabwe-psp-onboarding.md` |
| R5 | Rain recurring card charges | Unconfirmed by Rain | Written confirmation from Rain |
| R6 | Railway Git integration | If Railway also auto-deploys from GitHub, the new CI gate on `deploy-backend.yml` can be bypassed | Owner: confirm Railway deploys only through the workflow (`railway up`) |
| R7 | Penetration test / DAST | Not run against a live target | A staging environment and written authorisation |

## Engineering backlog (no external blocker)

| # | P | Item | Plan |
|---|---|---|---|
| E1 | P2 | ~~No frontend automated tests~~ **Done for pay, merchant, website and the admin console** (Playwright, real API/DB, CI): scenario specs + an every-page/every-button crawler (97 pages). Remaining: Boardroom, Expo customer app, the owner's super-admin sign-in | Maestro flows for the Expo app; Boardroom E2E |
| E2 | P3 | Every web page is opened and every visible button/tab/menu clicked by `crawl.spec.ts` (no crashes, no console errors, no 5xx, no dead links). The crawler can't judge whether a button does the *right* thing; that is asserted only for the journeys in the scenario specs | Add scenario specs for the remaining screens over time |
| E3 | P2 | 330 endpoint-methods never called by a backend test (Boardroom 45, merchant platform 37, admin network 21…) | Add tests area by area, money-moving routes first |
| E4 | P2 | 478 mypy findings (240 possible `None` dereferences) | Ratchet in CI; burn down in `app/payments`, `app/ledger`, `app/commerce` first |
| E5 | P3 | ~~Admin panel sends no idempotency keys~~ **Done 2026-12-05** | Per-action keys in the admin `useAction` helper (reset on danger-code retry) |
| E6 | P3 | Board document uploads accept broad file types (board members only, audited, hashed) | Add content sniffing per allowed type |
| E7 | P3 | ~~Retired Stitch endpoints~~ **Resolved 2026-12-05**: Stitch is the South African PSP again (`STITCH_WALLET_RAILS=true`) | Remove after confirming no live links use them |
| E8 | P3 | `account_fee_charges` unused | Remove or implement with the owner's pricing decision |
| E9 | P3 | Verify Google/Apple sign-in on merchant.bukkapay.com under the new CSP | One manual sign-in after deploy |
| E10 | P3 | Customer app native builds (iOS/Android) not built in this audit | EAS build in CI or before store release |
| E11 | P3 | ~~No load testing~~ **Script added 2026-12-05** (`loadtest/`); run it on staging | k6/Locust against staging for transfers, link payments, webhooks |
| E12 | P3 | `business.bukkapay.com` returns 404 (unused) | Remove the DNS record or redirect |

## Features that could not be independently verified end to end

Deposits and withdrawals through real rails, card spend through Rain, Paynow live payments, SMS delivery,
e-mail delivery, push notifications on devices, Google/Apple sign-in on devices. Each is covered by backend
tests with provider fakes and needs R1/R3 or a device to verify for real.
