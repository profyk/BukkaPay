# BukkaPay POS Connect — merchant-presented dynamic QR

*Your Wallet. Every Checkout.* A participating retailer's POS asks BukkaPay for a payment, shows the one-time QR
BukkaPay returns, the customer scans it with the BukkaPay app and pays from their wallet, and the POS is told by
signed webhook (or the status API). **Only merchant-presented dynamic QR**: there is no customer-presented code in
POS Connect (the customer's personal "My ID" QR is for person-to-person payments and is not a checkout method).

No retailer is integrated today. Retailers named in planning (Shoprite, Checkers, Pick n Pay, SPAR, Woolworths…) are
targets only; each needs a commercial agreement, its POS team's integration and testing.

## Architecture (reused, not duplicated)

| Concern | Where |
|---|---|
| Merchant authentication | existing developer platform API keys (`bkp_…`), new scopes `pos:read`, `pos:write`, `pos:refund`; test keys refused in production |
| Payment | one journal entry on the existing ledger (`kind = pos_payment`): customer wallet → merchant ledger account net of fee, fees to revenue; FX through the existing pools (`swap_service`) at the quoted rate |
| Fees | existing fee rules: product `pos_payment` (merchant fee) and `pos_customer_fee` (customer-facing; none configured → no fee) |
| Webhooks | existing signed merchant webhooks + outbox (retries with back-off, delivery history, replay with the same event id) |
| Customer authorisation | existing PIN / Face ID / fingerprint (`pin_service.verify_pin`) |
| Notifications, history | existing notifications and `transactions` rows |
| Adapters | `app/pos/adapters.py`: `rest` (BukkaPay JSON API). Vendor / retailer adapters (middleware, ISO 8583) only from that partner's documented specification |

Tables (migration 0076): `pos_integrations`, `pos_stores`, `pos_terminals`, `pos_payment_sessions`, `pos_refunds`.

## Payment flow

1. Cashier chooses BukkaPay → POS calls `POST /api/v1/pos/transactions` (Idempotency-Key header) with `storeId`,
   `terminalId`, `merchantReference`, `amount` (string, 2 decimals), `currency`, optional `description`,
   `basketReference`, `timestamp`.
2. BukkaPay validates the key, integration (live keys need an **active** integration), store and till, currency and
   limits, and returns `transactionId`, `status: qr_generated`, `expiresAt` and `qrPayload`
   (`bukkapay:pos:v1:<reference>:<signature>` — no amount, no merchant data, can't be edited).
3. POS renders `qrPayload` as a QR on its screen / customer display.
4. Customer scans in the app (Scan tab) → `POST /api/pos/scan`: merchant, store, till, amount, expiry and, per
   wallet, the debit amount, rate, conversion margin and any customer fee — shown before paying.
5. Customer picks a wallet and confirms with PIN / biometric → `POST /api/pos/pay` (with the debit amount they saw;
   if the rate moved, they are asked to confirm again).
6. The session is locked; the wallet debit and ledger posting happen in one transaction; the session is paid at
   most once (repeat taps return the same result, other payers are refused).
7. `pos.payment.succeeded` webhook (signed `X-BukkaPay-Signature: t=…,v1=HMAC_SHA256(secret, "t.body")`); fallback
   `GET /api/v1/pos/transactions/{id}`. A failed webhook never reverses a successful payment.

Statuses: `qr_generated → pending_customer → successful → partially_refunded / refunded`; or `expired` (job every
minute), `cancelled` (POS, before payment).

## Merchant API

| Method | Path | Scope |
|---|---|---|
| POST | `/api/v1/pos/transactions` | pos:write |
| POST | `/api/v1/pos/transactions/{id}/qr` | pos:write |
| GET | `/api/v1/pos/transactions/{id}` | pos:read |
| POST | `/api/v1/pos/transactions/{id}/cancel` | pos:write |
| POST | `/api/v1/pos/refunds` (`transactionId`, optional `amount`, `reason`) | pos:refund |

Every POST needs `Idempotency-Key`; the same key with a different request is refused (409/422).
Errors: 400 bad request / idempotency key, 401 key, 403 scope / integration, 404 unknown transaction, 409 state,
422 validation (amounts must be strings — floats are refused). Rate limit: 300 requests/minute per IP.

Webhook events: `pos.payment.pending`, `pos.payment.succeeded`, `pos.payment.failed`, `pos.payment.expired`,
`pos.payment.cancelled`, `pos.refund.succeeded`, `pos.refund.failed`. De-duplicate on the event id.

**Refunds** are paid from the merchant's BukkaPay balance back to the customer's wallet in the checkout currency;
fees are not returned. If the balance doesn't cover it, the refund is recorded as failed.

## Merchant dashboard (merchant.bukkapay.com → POS Connect)

Apply (KYB must be approved), register stores and tills with the codes the POS uses, see payments, refund (PIN),
settlement report (gross, fees, refunds, net added to the BukkaPay balance per day/currency). API keys and webhook
endpoints: Developers.

## Admin (Admin → Merchants & Agents → POS Connect)

Approve / reject / suspend integrations (reason required), per-merchant currencies, per-payment and daily limits,
QR lifetime (30–900 s); volume per currency (never summed across currencies), stores/tills, webhook failures;
transaction monitor. Fees: Fees & Limits (`pos_payment`, `pos_customer_fee`).

## Settlement

A successful payment credits the merchant's BukkaPay ledger account (net of fees) at once — the merchant payable.
Moving that balance to the merchant's bank is the existing settlement / payout flow; the settlement report keeps the
two apart.

## Sandbox

Test-mode API keys create `mode = test` sessions and are refused in production. Sandbox testing runs on a
**separate sandbox deployment** (sandbox-api.bukkapay.com: its own API, worker, database and Redis), so simulated money
never touches production wallets. In the sandbox, codes are `000000`, a test business is verified instantly and POS
Connect is activated on applying. See `docs/sandbox.md`.

## Developer portal (developers.bukkapay.com)

Separate Next.js app (`apps/pos-portal`, Vercel project `bukkapay-pos-portal`, deploys from `main`). Sign-in with
BukkaPay Business accounts; an organisation is a business, and owners, admins and managers can use it (others see it
greyed out). Production and Sandbox are separate environments with separate sessions; the Sandbox switch appears once
`NEXT_PUBLIC_SANDBOX_API_URL` is set.

| Page | What it does |
|---|---|
| Overview | integration status, request production access (the POS Connect application) |
| Credentials | `pos:*` API keys: create (shown once), rotate (old key valid 24 h), revoke; test keys only in the sandbox |
| Webhooks | endpoints (signing secret shown once), send test, delivery history, payload, replay |
| Activity | 30-day request counts, errors, recent requests and response times |
| POS simulator | sandbox only; a till that creates a payment, shows the QR, follows the status, retries, cancels, refunds |
| Stores & tills | register store and till codes, suspend / activate tills |
| Team | who has access (invites stay in the merchant dashboard) |
| Docs (`/docs`, public) | the POS Connect API, webhook verification in Node and Python |

The API only accepts browser calls from listed origins: `https://developers.bukkapay.com` is in `ALLOWED_ORIGINS` on
the API service (and must be added to the sandbox API's list too).

## Status

| Area | Status |
|---|---|
| Backend: sessions, QR, scan, pay (incl. FX), cancel, expiry, refunds, webhooks, adapters, admin & merchant APIs | COMPLETED AND TESTED (7 backend tests) |
| Customer app Scan & Pay (review, wallets, PIN/biometric, result) | COMPLETED (type-checked; not yet run on a device) |
| Merchant dashboard POS Connect page | COMPLETED (type-checked) |
| Admin POS Connect page | COMPLETED (type-checked) |
| POS developer portal (`apps/pos-portal`, developers.bukkapay.com) | COMPLETED AND DEPLOYED (2026-12-08, PR #71) |
| POS simulator (in the portal) | COMPLETED — usable once the sandbox exists (needs `NEXT_PUBLIC_SANDBOX_API_URL`) |
| Sandbox deployment | BLOCKED: needs a separate sandbox environment |
| Retailer / POS-vendor adapters | BLOCKED BY EXTERNAL DEPENDENCY (partner specifications, agreements) |
| Regulatory: acting as a payment facilitator for third-party retailers | Needs legal / SARB-PASA confirmation before live merchants |
