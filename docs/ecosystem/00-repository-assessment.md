# BukkaPay ecosystem expansion — Phase 1: repository assessment

_Date: 2026-12-03. Scope: the "Digital Finance & Commerce Ecosystem" master prompt. Source of truth: the code
on `main` (commit `ceb83c5`), not the prompt's description of it._

**Tagline:** BukkaPay — Powering Your Digital World.

## 1. What actually exists (verified in code)

| Area | Where | Notes |
|---|---|---|
| Backend | `backend/` FastAPI (Python 3.12), SQLAlchemy async, Alembic (58 migrations), arq worker | Railway (`api.bukkapay.com` + `worker`), migrations run on deploy |
| Database | Supabase PostgreSQL, **RLS on every table** (`app/db/rls.py`, deny-all for anon/authenticated; API connects as owner) | Every new table's migration must end with `rls.ENABLE` |
| Auth | **Own sessions** (`user_sessions`, Redis cache) — Supabase Auth is used only to send/verify **email codes**; Google/Apple ID tokens verified by the API | Prompt says "Supabase authentication": that is only partly true |
| Account types | `users.account_type` personal (customer app) / business (merchant dashboard); route gate in `app/governance/account_types.py` | Admins are separate people (DB triggers) |
| Admin | Vite/React panel (`apps/admin/artifacts/bukkapay-admin`), roles → permissions (`app/governance/permissions.py`), MFA, maker-checker approvals, danger code + reason on destructive routes, audit log on every admin mutation | |
| Customer app | Expo Router (`apps/customer`), 44 screens; **Explore Features already exists** = `pages/features-hub.tsx`, opened from the app-bar menu and the "More" quick action | Redesign it; do not add a second hub |
| Merchant app | Next.js 15 (`apps/merchant`), per-business routes `/m/[id]/…`: billing, customers, developers, insights, links, plan, qr, settings, settlements, staff, support, trade, transactions, verification | |
| Website | Next.js 15 (`apps/website`): about, cross-border, merchants, pricing, payment-links, trade, wallet, legal… | |
| Wallets | `wallet_cards` with `wallet_type`: **IB = `core_usd`**, **LB = `local_sub`** (ZAR/BWP); one wallet per currency (partial unique index) | Keep exactly these two |
| Ledger | Double-entry (`journal_entries`/`journal_lines`/`ledger_accounts`), segregated categories customer / merchant / system, HMAC tamper seal per entry, `posting.post` + `posting.reverse`, idempotency records, integrity verifier, proof of reserve | **The only ledger.** Merchant balances are `merchant:<id>:<CCY>` accounts |
| Fees | `fee_schedules`: versioned rules by product / country / currency / method / merchant category / customer type, % + fixed + min/max + cap, priority; the rule used is stored on each transaction | New fee products plug in here — no hard-coded % |
| Limits | `transaction_limits` per product × country/currency × KYC level | |
| Providers | `payment_providers` (type, mode sandbox/production, status, `credentials_ref` = env-var name only) + `provider_countries` (capabilities, currencies, status planned→live) + adapters: banking (`app/network/banking.py`), card issuers (`app/cards/issuers.py`: Rain, Paymentology stub), payout rails (`app/payouts/rails.py`: Onafriq, Africa rails), Yellow Card (`app/payments/yellowcard_service.py`, `merchant_payouts.py`) | This is already a provider-orchestration layer, per capability |
| Corridors / FX | `payment_corridors` (fails closed), `fx_quotes`, FX feed, spreads, `currency_corridors` | |
| Payouts | `payouts` + `payout_recipients` with states, idempotency, `RailRejected` vs `RailUnavailable`, statements for reconciliation; merchant payouts via Yellow Card (`MWD-`) | |
| Settlement / recon | `settlement_batches`/`lines`, `reconciliation_runs`/`items`, custodian reconciliation, treasury sync | |
| Compliance | `compliance_cases`, `risk_events`, `screening_results` (OpenSanctions hook), KYC levels 0–2, KYB for merchants, `closed_accounts` | |
| Webhooks in | `provider_webhooks` (signature-validated, exactly-once by event id) | |
| Webhooks out | `merchant_webhook_endpoints` + `app/merchants/webhooks_out.py`: signed `t=…,v1=HMAC`, via the **transactional outbox** (`outbox_events`: retries with back-off, `failed` after 10 = dead letter) | Events today: payment.succeeded, refund.succeeded, payout.submitted, payment_link.paid |
| Merchant API | `merchant_api_keys` (hashed, prefix, revoke) + `/merchant-api/checkout-links` | No scopes, no test/live split, no request log yet |
| Merchant plans | BukkaPay → merchant plans (`app/plans`), paid from the business balance via ledger | Not customer subscriptions |
| Notifications | in-app + push (Expo/Web Push) + email (Resend) + SMS (BulkSMS, new) | |
| Cards | Rain (live wiring pending owner's docs), smart routing IB/LB, JIT auth, clearings, disputes, card tokens | **No recurring card-not-present billing approved** |

## 2. Requirement → existing → plan

Legend: **Reuse** as is · **Extend** · **New** · **Blocked** (external dependency).

| Prompt requirement | Existing | Plan |
|---|---|---|
| Explore Features entry point | `features-hub.tsx` (static grid, a "Soon" badge) | **Extend**: server-driven sections/cards with real availability status |
| Feature flags, country/currency/KYC eligibility | none central (per-feature env flags; country status; provider coverage) | **New** `feature_flags` + per-country/currency rules; one server-side `require_feature()` used by every new route |
| Digital marketplace | none (merchants sell via QR, checkout links, payment links, trade invoices) | **New**: categories, products, plans, images, orders, reviews, fulfilment; sellers = existing `merchants` |
| Checkout | payment links / checkout links (acquiring), wallet payments, QR pay | **New** marketplace checkout that posts through `posting.post` from IB/LB wallet → merchant account + fee revenue |
| Customer subscriptions + recurring billing | merchant **plans** engine (BukkaPay→merchant) — not reusable as-is for customer↔merchant | **New** subscription engine (plans, mandates, schedules, attempts, invoices, events); worker job like `renew_merchant_plans` |
| Card-funded subscriptions | Rain card exists; no CNP recurring permission | **Blocked**: built as a disabled payment method until Rain confirms in writing |
| Global payments (customer) | cross-border transfers, corridors, payout rails, Yellow Card | **Reuse + Extend**: one Global Payments screen listing only corridors/rails that are live for the customer's country, currency and KYC |
| Global payouts (merchant) | merchant payouts via Yellow Card, settlements page | **Extend**: status model per prompt, beneficiaries, maker-checker over a threshold, reports |
| Payment orchestration | provider registry + coverage + per-capability adapters | **Extend**: one capability-based registry (`deposit`, `withdraw`, `payout`, `refund`, `status`, `webhook`, `reconcile`) so routing asks "who is live for this?" |
| Zimbabwe PSP | none | **New adapter skeleton, disabled**; no invented URLs/payloads/signatures; onboarding checklist |
| Ledger | complete | **Reuse**; new system accounts only for genuinely new money states (marketplace revenue, subscription fee revenue, refund liabilities if needed) |
| Merchant onboarding | business sign-up, KYB (company + individual), admin KYB review, OTP email | **Reuse**; add marketplace-seller approval as a separate admin decision |
| Developer platform | API keys, webhook endpoints, checkout-link API, developers page | **Extend**: scopes, test/live keys, request log, delivery history, admin replay, subscription/checkout session APIs |
| Admin control centre | 50+ pages incl. merchants, KYB, providers, corridors, fees, payouts, settlements, reconciliation, compliance, audit, SMS | **Extend**: ecosystem overview, marketplace moderation, subscriptions, feature flags, provider capability view |
| Website | pricing, merchants, payment links pages | **Extend**: Marketplace, Subscriptions, Global Payments, Developers, For Businesses nav |
| Notifications | in-app/push/email/SMS | **Reuse**: new events through `notification_service` |

## 3. Constraints and risks found

1. **Product scope shift.** Earlier owner direction (2026-11-23) was "cash replacement + AfCFTA trade". This prompt
   expands it to a digital-commerce marketplace. The prompt is the newer instruction; trade/FX/merchant-POS stay.
2. **App-store rules for digital goods.** Selling digital goods/subscriptions inside the iOS/Android apps can
   require the store's own billing. The marketplace backend stays billing-provider-neutral, and in-app checkout is
   controlled per platform (`web`, `ios`, `android`) by feature flags, **off on iOS/Android until the owner has
   reviewed current Apple/Google policy** (or legal advice). Browsing can stay on.
3. **Card recurring billing** must stay disabled until Rain confirms CNP recurring for the programme.
4. **Zimbabwe PSP** is unspecified: skeleton only.
5. **Yellow Card** production keys and the Rain live API are still pending from the owner (existing blockers).
6. **No regulatory claims.** Copy must not say "licensed/authorised"; features stay off where approval is unknown.
7. **Breaking-change risks:** none planned. All work is additive (new tables, new routes, new screens). The only
   modified existing surfaces: the Explore Features screen, the merchant sidebar, admin navigation, website nav.

## 4. Delivery plan (each phase: build → tests → full suite → push → deploy check)

| Phase | Contents |
|---|---|
| 2 Foundation | feature flags + eligibility engine (server-side), capability registry over existing providers, ZW PSP skeleton, fee products, permissions |
| 3 Customer | Explore Features (server-driven), Marketplace browse/search/detail, checkout (wallet), orders & receipts, My Subscriptions |
| 4 Merchant | products & plans, orders & fulfilment, subscribers, billing, payouts/global payouts, developer upgrades |
| 5 Admin | ecosystem overview, marketplace moderation & categories, subscriptions, feature flags, provider capabilities, payout approvals, reports |
| 6 Integrations | Yellow Card / Rain extension points, ZW PSP adapter framework, provider onboarding checklist |
| 7 Testing | API + ledger tests per phase (duplicates, concurrency, refunds, rounding, isolation) |
| 8 Docs | architecture, endpoints, env vars, runbooks, status matrix (implemented / awaiting credentials / awaiting approval) |

## 5. Owner decisions needed (work continues meanwhile, with the safe default)

| # | Decision | Safe default used until answered |
|---|---|---|
| D1 | Apple/Google policy for in-app digital purchases | In-app checkout **off** on iOS/Android; web checkout on |
| D2 | Marketplace commission and subscription fee rates | No fee unless an admin publishes a fee rule (`marketplace_sale`, `subscription_charge`) |
| D3 | Can merchants sell in USD only, or also ZAR/BWP? | Product currency must be one the customer holds (IB or LB); no auto-FX at checkout in v1 |
| D4 | Refund window / who pays refunds | Merchant-funded refunds from the merchant balance; window set per product |
| D5 | Rain recurring CNP | Disabled |
| D6 | Zimbabwe PSP identity + docs | Skeleton disabled |
