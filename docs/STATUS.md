# BukkaPay — status, done & to do

Last updated: 2026-12-05. Living document: update it with every pull request.

**Vision:** a pan-African cash-replacement and AfCFTA cross-border trade
super-app — ZAR, BWP and USD first — keeping everyday money and SME trade
inside a zero-cost closed-loop double-entry ledger, connected to regulated
rails (PayShap, PAPSS, mobile money, virtual cards) at the edges.

Related: [ledger & trade architecture](ledger-architecture.md) ·
[architecture](architecture.md) · [deployment](deployment.md) ·
[launch checklist](launch-checklist.md) · [legal review notes](legal-review-notes.md)

## Where things run

| Piece | Where | Deploys |
|---|---|---|
| API + worker (FastAPI, Python 3.12) | Railway, `api.bukkapay.com` | GitHub Actions "Deploy backend to Railway" on `main` (or `railway up`); migrations run on start |
| Database | Supabase PostgreSQL (pooler 6543), RLS on every table | Alembic migrations with the API |
| Customer app (Expo) | `app.bukkapay.com` + iOS/Android | Vercel on `main` |
| Merchant dashboard (Next.js 15) | `merchant.bukkapay.com` | Vercel on `main` |
| Admin panel (Vite/React) | `admin.bukkapay.com` | Vercel on `main` |
| Website (Next.js 15) | `www.bukkapay.com` | Vercel on `main` |

Every pull request runs CI: backend lint + full test suite on Postgres, the
four app typecheck/builds, dependency scan (fails on critical, fixable CVEs)
and secret detection.

---

## Done

### Accounts, sign-in and separation
- [x] **Personal vs Business accounts** (migration 0027): personal = BukkaPay app, business = merchant dashboard; one gate on every signed-in request; wrong-app sign-in is refused with a pointer to the right site.
- [x] **Admins are separate people:** an admin email can't be a customer/business account and vice versa (API + database triggers).
- [x] **Google sign-in** live on the customer app and merchant dashboard (one Google web client, shared with Supabase). Sign-up asks for username, phone and country.
- [x] **Merchant dashboard sign-up** (email, Google, Apple) creating Business accounts.
- [x] **Email codes only confirm a sign-up** (pop-up after sign-up or on the next sign-in of an unconfirmed account); never a way to sign in to a verified account. "Email me a sign-in code" removed.
- [x] **Branded emails everywhere:** the API's sender wraps every email in the BukkaPay layout; invite and password-reset redesigned; all six Supabase auth templates branded; Supabase redirect allow-list fixed (old Firebase URL removed).

### Admin & security
- [x] **Sole super admin** = the owner (profykersha18@gmail.com), enforced by DB trigger + unique index (0024): no one else can be made super admin; the owner can't be demoted, suspended, renamed or deleted.
- [x] **Admin invites:** emailed one-time link; the invitee sets a password and enrols an authenticator app (MFA) before the account exists; resend/cancel in the panel. Owner recovery invite via master key only.
- [x] **MFA fixed:** authenticator codes now match real apps (RFC 6238 test vectors); the code is asked for in a pop-up only after the password is accepted; admin MFA columns added in production (0026).
- [x] **Master key locked down:** in production it can only send the owner's recovery invite; first-time setup is closed.
- [x] **Only the owner appoints a CEO.** Admin sign-out ends the session on the server.
- [x] **Five more admin roles** (0029): Risk Analyst, KYC Analyst, Treasury Manager, Marketing Manager, Travel Manager — least privilege; only the owner's role manages admins.
- [x] **Endpoint hardening:** claim-link payouts need the PIN inside the locked transaction and PIN attempts are really counted; cash pickup confirmation is staff-only; payment-link payer lists owner-only; rate limits on admin login/setup, password reset, passkey sign-in, claim links, tenant lookup.
- [x] **Dependencies:** Next.js 14 → 15.5.28 + React 19 (merchant, website); shell-quote and tar patched (customer). Dependency scan clean. *(PR #34 — merge pending)*

### Admin panel
- [x] New pages: **Treasury** (platform wallet + every ledger account with postings), **Stokvels & contributions**, **Website enquiries** inbox.
- [x] **BukkaPay look:** purple theme, ink sidebar with logo tile and "Admin Console", avatar + role name.
- [x] Travel menu renamed to Airlines / Flight Routes.

### Travel & cards
- [x] **Flights platform:** one provider interface — BukkaPay inventory + **Duffel** (300+ airlines, on when `DUFFEL_ACCESS_TOKEN` is set). Airport search, merged fares, seat locking, airline-grade passenger checks (passport for international), PIN, ledger-backed booking/refund, booking reference; new customer flight screens.
- [x] **Buses retired** (0028): no new bus listings, existing ones switched off, history kept.
- [x] **Cards:** the app never invents or pads card numbers; wallets without an issued card show the issuer status.

### Ledger (Milestone 1) *(PR #35 — merge pending)*
- [x] **Strict segregation:** `ledger_accounts.category` = customer / merchant / system, tied to the code by check constraints.
- [x] **SYS_* chart of accounts** per currency (ZAR/USD/BWP): SAFEGUARD, FX_POOL, TRADE_ESCROW, REVENUE_FX / MERCHANT_FEES / ESCROW_FEES / CASHOUT / INTERCHANGE, FLIGHT_SETTLEMENT, CARD_HOLD_ESCROW.
- [x] **Proof of reserve:** custodian balance snapshots vs customer + merchant + escrow liabilities, per currency.
- [x] **AfCFTA trade schema:** trade invoices + items, escrow contracts, append-only escrow events, hash-chained trade receipts.
- [x] **Design doc:** [ledger-architecture.md](ledger-architecture.md).

### Push notifications *(2026-11-23)*
- [x] Every in-app notification is pushed through the outbox (same transaction), within ~10 s, to the person's phones (Expo push) and browsers (Web Push via /sw.js).
- [x] Per-category switches (money, cards, trade, support, news opt-in); security/account alerts always on; "show amounts on lock screen" privacy switch.
- [x] Tapping a notification opens the right screen; devices list, test send, home prompt; sign-out removes the device; a phone token moves to whoever signs in.
- [x] New alerts: every approved card payment, and payment links paid. Admin broadcasts go only to people who opted in to news, in pages.
- [x] Dead devices are removed (Expo receipts, Web Push 404/410); temporary failures retry with backoff.

### Rails, compliance and money safety *(2026-11-24)*: see [payment-stack.md](payment-stack.md)
- [x] **Book rail:** BukkaPay-to-BukkaPay cross-border transfers settle instantly against prefunded country pools; pool positions + maker-checker `treasury.rebalance`. Corridors have backup rails with automatic failover.
- [x] **Screening:** OpenSanctions/yente before KYC/KYB approval (a confident sanctions hit freezes); monthly rescreen. New rules: structuring, rapid pass-through, many incoming payments, high-risk jurisdiction; one alert per rule per person per day.
- [x] **Funds gate:** every payment is checked (locked) before anything is attempted; empty wallet → `402 no_funds` with a Top up prompt. Empty wallets' cards pause at the issuer and resume on top-up. Payment-link bank payouts book before paying out. No daily failed card-fee alerts.
- [x] **App:** Transfer tab rebuilt (it only faked success before): send, move between own wallets (`POST /api/wallets/move`), swap, withdraw. Top-up checks Stitch status and handles the bank return. The card Verify button opens ID verification. Profile and settings redesigned.

### Public pay app *(2026-11-24)*: `apps/pay` → pay.bukkapay.com
- [x] Payment links, claims and trade invoices on their own app with no session, a nonce CSP, no-referrer/noindex/no-store and allow-listed redirects. Old `app.bukkapay.com/pay/{id}` links keep working; new links use pay.bukkapay.com.
- [x] API privacy: public link view and invoice PDF hide payers, payout bank details, billed-customer contact and owner ID; public claim data no longer includes the cash pickup code.

### Paymentology cards + Onafriq payouts *(2026-11-25)*: [paymentology.md](integrations/paymentology.md), [onafriq.md](integrations/onafriq.md)
- [x] One Visa card per customer spending from a switchable active wallet; locked FX per authorization; fraud rules; processor timeout budget; disputes; audited state machines.
- [x] Payouts to banks and mobile wallets in 12 countries: recipients, 60 s locked quotes, compliance + recipient screening, in-transit ledger, idempotent execution, signed webhooks, automatic refunds, daily reconciliation, free in-network shortcut. App: Send abroad.
- [x] Mock provider server (`backend/mock_providers`) + end-to-end tests.
- [ ] **Vendor docs:** both adapters are typed stubs (`TODO(vendor-docs)`); add the docs under `docs/vendors/` and fill in `app/cards/paymentology.py` and `app/payouts/onafriq.py`.

### Revenue, pricing & cash agents *(2026-11-25, branch `revenue-agents-pricing`)*
- [x] Monthly account fee from the customer's main wallet: one decision per customer per month (charged / due / waived), retried daily, waived after day 25. Never creates debt. Waived for the sign-up month, unverified, frozen, inactive months. Revenue → `SYS_REVENUE_ACCOUNT_FEES`. App: `GET /api/pricing/my-plan`.
- [x] Cash agents: KYB-approved merchants, approved by an admin. Cash-in from the agent's float (customer pays nothing, agent earns 0.5%). Cash-out with a one-time 8-digit code (30 min): money held in `SYS_AGENT_CASHOUT_HOLD`, agent keeps 60% of the fee, rest → `SYS_REVENUE_CASHOUT`. Unused codes refunded automatically. An agent is locked out for 15 min after 5 wrong codes. The hold counts in proof of reserve and is reconciled against open codes.
- [x] Admin: `/api/admin/pricing/settings` (waivers, commission, code TTL), `/pricing/simulate`, `/revenue` (net revenue by stream, commissions as cost), `/account-fees`, `/agents`.
- [x] New fee products: `account_monthly`, `cash_out`, `payout`, `card_foreign_transaction`, `card_atm_withdrawal`. Migration `0036_revenue_agents` (additive).
- [ ] **Set prices:** no fee rules are seeded, so the monthly fee and cash-out fee are 0 (no charge) until an admin adds `account_monthly` / `cash_out` rules per country/currency.
- [x] Screens: customer app *Cash agents* (withdraw code, deposit, agent finder, history) and *My plan*; merchant dashboard *Cash agent* (apply, float, cash-in, cash-out by code); admin *Revenue & Pricing*, *Cash Agents*.

### Africa rollout, money controls, weekly settlement *(2026-11-25)*: [africa-rollout.md](africa-rollout.md)
- [x] All 55 AU members with full reference data; countries locked (no sign-up or sign-in) until the readiness checklist passes and a second admin approves the unlock. Migration `0037_africa_rollout`.
- [x] Provider coverage per country; recommended stack (Onafriq, pawaPay, PAPSS, TCIB, Smile ID, Paymentology, Ecobank) seeded as planned. Admin Countries checklist and Providers coverage screens.
- [x] Admin money adjustments: wallet ID only, named source of funds, one-time bank refs and reversals, conflict-of-interest checks, owner sign-off above limits, customer notified, Money controls report.
- [x] Weekly cross-border settlement runs (Mondays 06:00 UTC + button), bank instructions CSV, maker-checker booking. Migration `0038_settlement_runs`.
- [ ] Contracts: mark provider coverage live per country as contracts are signed; record custodians.

### Analytics & brand *(2026-11-25)*
- [x] Server-side analytics per currency with previous-period comparison and plain-language insights: customer *Money insights* (cash flow, categories, payees, weekdays, monthly spending goal), merchant *Insights* (sales trend, busiest hours/days, repeat and top customers), admin *Growth & analytics* (signups, active customers, volume, net revenue, countries, KYC funnel, agents).
- [x] New BukkaPay logo and app icon everywhere: Expo app icon, Android adaptive/monochrome/notification icons, splash, PWA/favicons, admin console, merchant, pay and website, sign-in/sign-up screens, social preview images. Source in `assets/brand/`.

### Workflows
- [x] CI and deploy workflows all repaired (Trivy version, pinned ruff rules, admin TypeScript, Railway service names, scan permissions); customer web deploy is manual-only (Vercel builds production).

---

### Card top-ups + Access Bank safeguarding *(2026-12-05)*: [card-topups-and-safeguarding.md](card-topups-and-safeguarding.md)
- [x] **Card top-ups across Southern Africa**: Stitch (South Africa), DPO Pay (Botswana, Namibia, Zambia, Mozambique, Lesotho, Eswatini, Malawi, Angola). Hosted 3-D Secure page, server-side result check, credit once, worker polling. Migration `0068_card_topups_access_bank`.
- [x] **Fraud controls**: KYC required, daily caps (new vs known card), cardholder name match, max cards per 30 days, hold before card money can leave BukkaPay (`funds_on_hold`), review queue (credit / refund), chargebacks with clawback and loss booking.
- [x] **Access Bank as safeguarding bank**: custodians + country links seeded (ZA, BW, NA, ZM, MZ, AO); proof of reserve and treasury check count the trust accounts; overdue-statement alert; acquirer settlements post into `treasury:local_bank`.
- [x] Stitch Instant EFT can come back for South Africa (`STITCH_WALLET_RAILS=true`); local-wallet countries configurable (`LOCAL_WALLET_COUNTRIES`).
- [x] App: card option on Add money (KYC prompt, limits, fee, hold explained, sandbox simulate).
- [ ] **Run the backend tests** (full suite, incl. `tests/test_card_topup.py`) — written but not run (no Postgres/Python deps in the build environment).
- [ ] Contracts: Access Bank trust accounts (start with SA or BW); DPO Pay merchant account; Stitch card acquiring.
- [ ] Stitch card API adapter (`StitchCardAcquirer`, TODO(vendor-docs)); Access Bank statement API.
- [x] Admin console: **Card Top-ups & Banks** (review queue, chargebacks, settlements, bank statements); every admin action sends an Idempotency-Key (gap E5).
- [x] **Ecobank** as safeguarding bank for **West and East Africa** (migration 0069: NG, GH, CFA countries, GN, SL, LR, GM, CV; KE, UG, TZ, RW, BI, SS); **Access Bank** for Southern Africa. Custody checks count all safeguarding banks.
- [ ] Zimbabwe and Malawi: no Access Bank there; choose their safeguarding bank.
- [x] **Card payments on payment links and invoices** through the same acquirers (`ACQUIRER_ENV=live`), personal and merchant links; pay page returns and confirms.
- [x] **Southern Africa currencies** (migration 0070): swap pairs and local ⇄ USD move fees for NAD, ZMW, MZN, LSL, SZL, MWK, AOA; Yellow Card and local wallets follow `LOCAL_WALLET_COUNTRIES`.
- [x] **Failover**: when Yellow Card is down, top-up / withdrawal errors list the other live providers in the customer's country (`code: provider_unavailable`).
- [x] **Idempotency**: the customer app sends a key on every money request; `IDEMPOTENCY_REQUIRED=true` makes money routes refuse requests without one (switch on once old app versions are gone).
- [x] **Load test**: `loadtest/money-paths.k6.js` (staging only).
- [x] **Launch from secrets** ([LAUNCH.md](LAUNCH.md)): partner modes default to `auto` (live in production when their secrets are set); every deploy runs `python -m app.launch sync` (providers live, trust accounts, compliance sign-offs, limits, countries opened when ready); readiness in Admin and `python -m app.launch check`; 3% default card fee.
- [x] **DPO Pay footprint** (migration 0071): ZA (backup to Stitch), BW, NA, ZM, MW, ZW, KE, UG, TZ, RW, GH, NG, CI, ET, MU; removed from MZ, LS, SZ, AO (not confirmed).
- [ ] Set the card fee rule (`deposit`, method `card`).

## To do

### Needs the owner
- [ ] **Merge PR #34** (security upgrades), then **PR #35** (Milestone 1) and **PR #36** (website).
- [ ] **Rotate the Supabase database password** (part of it appeared in an error message), then update `DATABASE_URL` on Railway (API + worker) and `Documents\BukkaPay-backups\supabase-db-url.txt`.
- [ ] **Revoke the Supabase access token** used for the config script, and delete `Documents\BukkaPay-backups\supabase-access-token.txt`.
- [ ] **Duffel access token** (test first) → Railway `DUFFEL_ACCESS_TOKEN`; fund the Duffel balance before live bookings.
- [ ] **Apple Sign In:** Apple Developer account, Services ID for `app.` and `merchant.bukkapay.com`.
- [ ] **Company details** in Admin → Legal Documents (legal name, registration number, address, Information Officer) so legal pages lose their placeholders; publish reviewed versions.
- [ ] Check whether any account converted to Business still has money in a personal wallet.

### Milestone 2 — Backend APIs, trade escrow, receipts, webhooks, rails *(PR #37)*
- [x] Trade invoices (itemised, HS codes), Instant Pay, Protected Escrow Pay (fund → confirm / dispute → admin resolve, 14-day auto-release), cross-currency payment through the FX pools.
- [x] Hash-chained AfCFTA Trade & Payment Receipts (JSON + PDF) with public verification.
- [x] `swapCurrency` between own wallets (rate + spread → SYS_REVENUE_FX, price protection).
- [x] Fees routed: merchant fees → SYS_REVENUE_MERCHANT_FEES, withdrawal fees → SYS_REVENUE_CASHOUT, escrow fees → SYS_REVENUE_ESCROW_FEES.
- [x] Pricing (migration 0031): P2P free, merchant payments 1.0%, trade escrow 1.0% (clamped 1.0–1.5%).
- [x] Card issuer webhooks at `/webhooks/card/{auth,settle,reverse}` (signed, exactly-once settle/reverse).
- [x] Partner adapters: mobile money, Yellow Card / PAPSS / ADLA treasury rebalancing, Smile ID KYC — sandbox + live, live refuses until configured.
- [x] Admin endpoints: escrow dispute desk, proof of reserve, custodian balance capture.
- [ ] Required `Idempotency-Key` on the *existing* money endpoints (new trade/swap endpoints already require it) — do with the app updates in Milestone 3 so clients send keys first.
- [ ] Wire Smile ID into the KYC flow and mobile money into add/withdraw money once partners are signed.

### Milestone 3 — Customer & trader app *(PR #38)*
- [x] Home wallet switcher (ZAR/BWP/USD); Scan QR is the bottom-centre tab; Swap and Supplier quick actions.
- [x] Swap screen (live quote, rate + spread, PIN, price protection).
- [x] Pay Supplier hub: invoice from link `/trade/TINV-…`, QR or reference; Instant vs Protected Escrow Pay; auto-FX from any wallet; receipt download/share; My escrows.
- [x] Escrow detail: confirm goods, dispute, timeline, receipts.
- [x] Every new money call sends an Idempotency-Key reused on retry.
- [x] Idempotency on every money route (Redis middleware); both apps send keys automatically on every mutating request *(PR #41)*.
- [x] Cards page shows only issued Visa cards (virtual and physical) in the wallet-card design; tap a card to open it.
- [x] Tap to pay, our side end to end: PIN-confirmed provisioning API, phone-token payments run through the contactless control, inactive/foreign tokens are declined (`token_inactive`), "Pay with your phone" screen with per-phone tap steps.
- [ ] **Tap to pay, native last mile:** ship the `BukkaPayWalletProvisioning` native module (Apple PKAddPaymentPassViewController / Google TapAndPay pushTokenize) in an EAS build. Blocked on: signed BIN sponsor/issuer-processor, Apple payment-pass provisioning entitlement, Google TapAndPay allow-list. Until then the app explains this instead of creating tokens it can't finish.
- [ ] **Stitch production credentials** on Railway (API reports `configured: false`, so top-ups and withdrawals are off until set).
- [ ] **pay.bukkapay.com:** `ALLOWED_ORIGINS` already includes it on Railway (queued, applies on the next deploy). Deploy the backend (`railway up` for API and worker).
- [ ] **Screening:** `SCREENING_API_URL=https://api.opensanctions.org` + `SCREENING_API_KEY` on Railway API and worker.
- [ ] **Partners** (in this order, see payment-stack.md §5): custodian trust accounts (SA, BW) → Paymentology + sponsor bank → Orange Money BW → Onafriq/Thunes quotes → Smile ID KYB.
- [ ] **Push keys:** set `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` on Railway API **and** worker (web push stays off until then); optional `EXPO_ACCESS_TOKEN`. Native pushes need an EAS build with FCM (Android) and APNs (iOS) credentials uploaded to Expo.
- [ ] Physical card ordering (delivery address, fee, activation) once the issuer supports physical cards.
- [ ] Add/withdraw via mobile money once a BW operator is signed.

### Milestone 4 — Merchant & wholesaler POS *(PR #39)*
- [x] Trade invoice builder (items, HS codes, origin, ZAR/BWP/USD, instant/escrow/either, incoterm, tax) with WhatsApp share; invoice list and cancel.
- [x] Escrow view for suppliers (held, net after fee, release date, dispute).
- [x] Till alert: banner, chime and spoken "Payment received: R150.00" for every new payment.
- [ ] Auto-FX settlement for merchants accepting a foreign-currency wallet at the QR till (trade invoices already convert).
- [ ] Supplier payouts to other BukkaPay businesses.

### Milestone 5 — Admin & treasury *(PR #40)*
- [x] Safeguarding monitor: owed vs held per currency, surplus/shortfall, coverage, stale custodian figures, record custodian balances.
- [x] Trade escrow desk: counts, held per currency, dispute queue, timeline, release/refund with a recorded decision.
- [x] FX desk: swap rates and spreads per pair (guarded against >10% jumps and audited), FX pool positions and FX revenue; trade_escrow can be managed on Fees & Limits *(PR #47)*.
- [ ] Treasury rebalancing screen on top of `app.integrations.partners.treasury`.
- [x] AfCFTA trade report CSV (one row per invoice line: HS code, origin, parties, countries, escrow outcome), with the export audited *(PR #47)*.

### Product focus & clean-up *(PR #41)*
- [x] **Rental retired.** Rent collection (properties, tenants, rent links) is outside BukkaPay's core of cash replacement plus cross-border trade. The API routes, service, schemas and the customer and merchant screens are removed. Tables and past rent payments are kept, since the ledger is immutable. Anyone who wants to collect rent can use payment links, bills or QR.
- [x] Removed the unreachable gamification screen, the dead "Referral Program" tile and the Replit artifact config.
- [x] Removed 35 unused admin UI components.
- [x] Pay Supplier and Swap now appear in the features hub and search; the scanner opens trade invoice QR codes.

### Admin console & platform hygiene *(PR #47)*
- [x] New sign-in portal and app icon; installable as **BukkaPay Console** (browser install, deliberately not in app stores); fixed the MFA code input.
- [x] Removed 22 unused admin packages; React 19.3.1 across the web apps; GitHub Actions v7.
- [ ] Dependabot: Next 16 (#29), TypeScript 7 (#3) and Expo-pinned packages (#4, #6, #9) were closed. Upgrade them deliberately (Next 16 migration; Expo SDK upgrade), not one at a time.

### Website
- [x] Redesign www.bukkapay.com around the cash-replacement and AfCFTA trade vision: new look, new home, /trade and /travel pages, new default copy *(PR #36 — merge pending)*.
- [ ] After merging #36, reset Admin → Website → Home if an admin had saved older homepage text (saved text overrides the new defaults).

---

## Pull request log

| PR | What | Status |
|---|---|---|
| #32 | Flights with airline APIs, buses retired, no invented card numbers | merged |
| #33 | Five admin roles, Treasury/Stokvels/Enquiries, admin look | merged |
| #34 | Next.js 15.5.28 + React 19, shell-quote/tar patches | open — all checks green |
| #35 | Milestone 1: ledger segregation, SYS_* chart, proof of reserve, trade schema | open — all checks green |
| #37 | Milestone 2: trade escrow, receipts, swaps, card webhooks, partner adapters, pricing | open — base #35 |
| #38 | Milestone 3: customer app | open — base #37 |
| #39 | Milestone 4: merchant trade invoices & till alerts | open — base #38 |
| #40 | Milestone 5: safeguarding monitor & escrow desk | open — base #39 |
| #41 | Idempotency everywhere, rental retired, clean-up | open, based on #40 |
| #36 | Website redesign: cash-free Africa and AfCFTA trade vision | open — green except dependency scan (clears once #34 is in `main`) |
