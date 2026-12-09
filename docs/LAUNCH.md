# Launching BukkaPay: add secrets, deploy

The backend switches each partner on from its credentials. On every deploy Railway runs
`alembic upgrade head` then `python -m app.launch sync`, which:

1. turns on every partner whose secrets are set (provider `active`, coverage `live` in `LAUNCH_COUNTRIES`);
2. activates each country's safeguarding bank listed in `SAFEGUARDING_ACCOUNTS`;
3. records the compliance sign-offs in `COMPLIANCE_SIGNOFFS`;
4. enables local wallets and adds default limits (scaled from South Africa's) where a launch country has none;
5. opens each launch country whose readiness checklist passes.

It never switches anything *off*, and a failure never blocks a deploy (it's logged as `launch_sync_failed`).

Check what's missing at any time: Admin → Treasury & Finance → **Card Top-ups & Banks** → *Launch
readiness*, `GET /api/admin/launch/readiness`, or `railway run python -m app.launch check`.

## Secrets to set on Railway (API **and** worker)

| Group | Secrets | Switches on |
|---|---|---|
| Core (already set) | `OWNER_EMAIL` (**new, required**: your owner admin login), `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `ADMIN_API_KEY`, `CARD_DATA_KEY`, `LEDGER_SEAL_KEY`, `ALLOWED_ORIGINS`, `API_BASE_URL`, `APP_URL`, `ENV=production` | the API |
| Yellow Card | `YELLOWCARD_API_KEY`, `YELLOWCARD_API_SECRET`, `YELLOWCARD_WEBHOOK_SECRET` | USD custody, FX, bank / mobile-money top-ups and withdrawals |
| Stitch | `STITCH_CLIENT_ID`, `STITCH_CLIENT_SECRET`, `BUKKAPAY_ACCOUNT_NUMBER`, `BUKKAPAY_BANK_ID`, `BUKKAPAY_BRANCH_CODE` (the Access Bank SA trust account) | South African Instant EFT top-ups and withdrawals |
| DPO Pay | `DPO_COMPANY_TOKEN`, `DPO_SERVICE_TYPE` | card top-ups and payment-link cards in ZA (until Stitch cards), BW, NA, ZM, MW, ZW, KE, UG, TZ, RW, GH, NG, CI, ET, MU |
| Rain | `RAIN_API_KEY`, `RAIN_BASE_URL`, `RAIN_WEBHOOK_SECRET`, `RAIN_COLLATERAL_ADDRESS` | Visa cards |
| Paynow | `PAYNOW_INTEGRATION_ID`, `PAYNOW_INTEGRATION_KEY` | Zimbabwe top-ups and link payments |
| Smile ID | `SMILE_ID_PARTNER_ID`, `SMILE_ID_API_KEY`, `SMILE_ID_SANDBOX=false` | the "live identity verification" item of country readiness |
| Email / SMS | `RESEND_API_KEY`, `BULKSMS_TOKEN_ID`, `BULKSMS_TOKEN_SECRET` | sign-up codes, receipts |
| Push | `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `EXPO_ACCESS_TOKEN` | notifications |
| Screening | `SCREENING_API_URL=https://api.opensanctions.org`, `SCREENING_API_KEY` | sanctions screening |
| Sign-in, flights | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `DUFFEL_ACCESS_TOKEN` | Google sign-in, flights |
| Launch | `LAUNCH_COUNTRIES=ZA,BW`, `SAFEGUARDING_ACCOUNTS=ZA:<trust account ref>,BW:<ref>`, `COMPLIANCE_SIGNOFFS=ZA=SARB\|Sponsor bank (Access Bank South Africa),BW=Bank of Botswana\|EPS licence` | countries open |

Webhook URLs to give partners: Yellow Card `…/api/webhooks/yellowcard`, DPO Pay notifications
`…/api/webhooks/card-topup/dpo` (top-ups) and `…/api/webhooks/acquirer/dpo` (links), Rain
`…/api/v1/webhooks/rain/authorize`, Paynow `…/api/webhooks/paynow`.

## Code status (2026-12-09)

The code is ready: every partner below is switched on by its secrets alone, and Admin → Card top-ups → **Launch
readiness** lists exactly what is still missing (partners, platform secrets, countries). Two features also need the
partner's API documentation before they can be coded: Stitch **card** checkout and Onafriq payouts (both fail closed
today). Everything else in this file is secrets, contracts and owner decisions.

Also set before the first real money moves (not partner secrets):

| Secret | Why |
|---|---|
| `LEDGER_SEAL_KEY` | Dedicated key for the tamper-evident ledger seal (today it is derived from `SECRET_KEY`). Set it **before** the first real transaction: changing it later breaks verification of earlier seals. Generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. |
| `TURNSTILE_SECRET_KEY` | Human check on merchant / admin / boardroom sign-in (set 2026-12-09). Delete it to switch the check off. |
| `GOOGLE_CLIENT_IDS` | Google sign-in (already set; either `GOOGLE_CLIENT_ID` or `GOOGLE_CLIENT_IDS` works). |

Sandbox: payment links point at `PAY_WEB_URL`. A sandbox pay site (the `apps/pay` project with
`NEXT_PUBLIC_API_URL=https://sandbox-api.bukkapay.com`) and `PAY_WEB_URL` set to it in the sandbox environment close the
"sandbox links open the live pay page" gap — no code change needed.

## Defaults that apply unless you change them in Admin

- Card top-up fee 3% (`CARD_TOPUP_FEE_PERCENT`), or the admin's `deposit`/`card` fee rule.
- Card top-up limits: USD 100/day new customer, USD 1,000/day after 7 days; 72 h / 24 h hold before card money can leave.
- Local ⇄ USD wallet moves 2%; withdrawal fees as seeded; P2P free.
- Monthly account fee and cash-out fee: 0 until you add rules.

## Not solved by secrets

- **Contracts**: Access Bank / Ecobank trust accounts, DPO, Stitch, Yellow Card, Rain, Smile ID.
- **Legal**: licence route per country (sponsor bank in South Africa, EPS licence in Botswana) and the USD wallet opinion; company details in Admin → Legal Documents.
- **Code that needs partner API docs**: Stitch card checkout, Onafriq, bank statement APIs.
- **Before the first real customer**: run the full backend test suite and the E2E suite, then a small live test per partner (one top-up, one withdrawal, one card payment) with your own money.
- Mobile apps: EAS builds with push credentials; Apple Sign In setup.
