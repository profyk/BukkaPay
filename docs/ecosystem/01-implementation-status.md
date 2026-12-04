# BukkaPay ecosystem — implementation status

_Living document. Phases 1–3 delivered 2026-12-03; merchant global payouts and the developer platform 2026-12-04._

Legend: ✅ fully implemented & tested · 🔑 implemented, awaiting provider credentials · 📝 implemented, awaiting
provider/partner approval · ⚖️ awaiting legal/regulatory or app-store decision · ⏳ not implemented yet.

## Status matrix

| Area | Status | Notes |
|---|---|---|
| Repository assessment | ✅ | `00-repository-assessment.md` |
| Feature flags + server-side eligibility (status, KYC, account type, country, currency, platform) | ✅ | `app/features`, Admin → Features & Providers; migration 0059 |
| Explore Features (server-driven, real availability) | ✅ | Customer app `features-hub` |
| Provider capability registry (code × contract × credentials) | ✅ | `app/orchestration/registry.py`; admin matrix |
| Zimbabwe PSP | 📝 | Slot `zim_momo` (mock outside production, refuses in production); checklist `zimbabwe-psp-onboarding.md` |
| Marketplace: sellers, products, plans, moderation, categories | ✅ | Admin approval required (seller needs KYB approved) |
| Marketplace checkout from IB/LB wallet (one ledger entry, fee to BukkaPay, rest to merchant) | ✅ | Idempotent, PIN, server-side availability |
| In-app checkout on iOS/Android | ⚖️ | Off by flag `marketplace.checkout` (platforms = web) until Apple/Google rules are reviewed |
| Delivery: access link / download / licence (automatic after payment), merchant API / manual | ✅ | `order.paid` / `order.completed` webhooks |
| Refunds (merchant, full, compensating entry) | ✅ | Partial refunds ⏳ |
| Reviews (buyers only) | ✅ | Moderation (hide) ⏳ in UI |
| Subscriptions: mandates, invoices, attempts, renewals, retries, grace, expiry, cancel, plan change at renewal, trial once | ✅ | Worker jobs `bill_customer_subscriptions` (every 30 min), `subscription_renewal_reminders` (daily) |
| Card-funded subscriptions | 📝 | Flag `subscriptions.card_payments` disabled until Rain confirms recurring CNP |
| Merchant dashboard: marketplace, orders, subscribers (CSV) | ✅ | `/m/[id]/marketplace` |
| Admin: marketplace moderation, ecosystem overview, subscriptions (read-only mandates, cancel with danger code) | ✅ | |
| Global Payments (customer) | ✅ reuse | Explore card → existing cross-border screen; corridors decide what's offered |
| Global payouts (merchant): beneficiaries, FX quote, owner approval (maker-checker), BukkaPay review over threshold, duplicate guard, limits, screening, CSV | ✅ | Shared payout engine (migration 0061); flag `merchant.global_payouts` coming soon until rails are live |
| Global payouts through real rails | 🔑 | Yellow Card / Onafriq / ZW keys; mock rail outside production |
| Bulk payouts | ⏳ | Only where provider and regulation permit; not built |
| Developer platform: scoped live/test keys, rotation with 24 h grace, request logs (90 days) + usage, webhook delivery history, dead letters, merchant + admin replay, test events | ✅ | Migration 0062 |
| Merchant API: orders, fulfil, refund, subscriptions, cancel, invoices, transactions, subscription sessions | ✅ | Per-route scopes; existing checkout-link API unchanged (old keys keep checkout scope) |
| Sandbox environment for test keys | ⏳ | Test keys refused in production by design |
| Website pages (Marketplace, Subscriptions, Global Payments, Developers, For Businesses) | ✅ | 9eef549 |
| Fees | ✅ | Admin fee rules `marketplace_sale` (default 7%), `subscription_charge` (5%), `contribution` (3%), seeded only where no rule existed; editable in Fees |
| Marketplace refunds: partial (fee returned in proportion), customer requests → merchant → BukkaPay after 5 days, abuse limits | ✅ | Migration 0063 |
| Biometric sign-in with per-device credentials (no password on the phone), device list + revoke | ✅ | Migration 0064 |
| Paynow (Zimbabwe) collections: wallet top-ups + USD payment links/contributions via EcoCash, OneMoney, InnBucks, O'mari, card/Zimswitch | 🔑 | Built + tested, off until keys/provider/flag (docs/ecosystem/zimbabwe-psp-onboarding.md); migration 0066 |
| Contribution campaigns (funeral, church, wedding, event…): shareable pay-page link, any amount, wallet/card/bank, straight to the organiser's wallet less fee, end date shown, admin report + suspend | ✅ | Migration 0065 |

## Money flow (existing ledger only)

Purchase / renewal: `debit wallet:<card>` (amount) · `credit merchant:<id>:<CCY>` (amount − fee) ·
`credit revenue:marketplace:<CCY>` or `revenue:subscription_fees:<CCY>` (fee). Refund = `posting.reverse`.
No new wallets. Orders and invoices point at their journal entries.

## How to switch the marketplace on (owner)

1. Admin → Revenue/Fees: publish fee rules `marketplace_sale` and `subscription_charge` (or leave none = 0%).
2. Admin → Features & Providers: `marketplace.selling` → live. Merchants can apply.
3. Approve merchants' KYB, then their seller applications (Admin → Marketplace → Sellers), then products.
4. `marketplace` and `subscriptions` → live for customers. `marketplace.checkout` stays web-only until the
   app-store review (D1) is done.

## Endpoints added

Customer: `GET /api/features/explore`, `GET /api/features/{key}`, `GET /api/marketplace/home`,
`GET /api/marketplace/products`, `GET /api/marketplace/products/{id|slug}`, `GET /api/marketplace/categories`,
`GET /api/marketplace/plans/{id}/checkout`, `POST /api/marketplace/checkout`, `GET /api/marketplace/orders[/{id}]`,
`POST /api/marketplace/products/{id}/reviews`, `GET /api/subscriptions[/{id}]`,
`POST /api/subscriptions/{id}/cancel|change-plan|retry|wallet`.

Merchant: `GET /api/merchants/{id}/marketplace`, `POST …/marketplace/seller`, `POST|PATCH …/marketplace/products[/{pid}]`,
`POST …/products/{pid}/plans|submit|archive`, `POST …/plans/{plan}/deactivate`, `GET …/marketplace/orders`,
`POST …/orders/{oid}/fulfil|refund`, `GET …/marketplace/subscribers`, `POST …/subscriptions/{sid}/cancel`,
`GET …/marketplace/categories`.

Admin: `GET|PATCH /api/admin/feature-flags[/{key}]`, `GET /api/admin/providers/capabilities`,
`GET /api/admin/marketplace/sellers|products|orders|categories`, `POST …/sellers/{mid}/review`,
`POST …/products/{pid}/review`, `POST|PATCH …/categories`, `GET /api/admin/subscriptions[/{id}]`,
`POST /api/admin/subscriptions/{id}/cancel`, `GET /api/admin/ecosystem/overview`.

Merchant global payouts: `GET /api/merchants/{id}/global-payouts[/overview|/beneficiaries]`, `POST …/beneficiaries`,
`POST …/global-payouts/quote`, `POST …/global-payouts/{pid}/submit|approve|reject`; admin `GET /api/admin/global-payouts`,
`POST …/global-payouts/{pid}/review`, `PUT …/global-payouts/thresholds`.

Developer: `GET /api/merchants/{id}/developer`, `POST …/developer/keys[/{kid}/rotate]`, `GET …/developer/deliveries`,
`POST …/deliveries/{did}/replay`, `POST …/developer/webhooks/{eid}/test`; merchant API `/api/merchant-api/orders[/{id}][/fulfil|/refund]`,
`/subscriptions[/{id}][/cancel]`, `/invoices`, `/transactions`, `/subscription-sessions`; admin `/api/admin/developer/deliveries[/{id}/replay]`,
`/api/admin/developer/usage`.

Danger code + reason: feature flag changes, seller/product reviews, admin subscription cancel, global payout
review and thresholds.

Webhook events added: `order.paid`, `order.completed`, `payment.refunded`, `subscription.created|renewed|cancelled|payment_failed|expired`, `payout.completed|failed`, `ping` (test).

## Migrations

0059 `feature_flags` (seeded), 0060 marketplace & subscriptions (11 tables, categories seeded), 0061 merchant
global payouts (columns/statuses on payouts), 0062 developer platform, 0063 refunds + fee defaults, 0064 biometric
devices, 0065 contribution campaigns, 0066 Paynow provider (inactive) + `paynow` payment method. All additive,
RLS on, rehearsed (upgrade → downgrade → upgrade) and diffed against the models (identical).

## Environment variables

Paynow: `PAYNOW_MODE` (off|test|live), `PAYNOW_INTEGRATION_ID`, `PAYNOW_INTEGRATION_KEY`, `PAYNOW_AUTH_EMAIL` (test mode), `PAYNOW_CURRENCY` (USD). See the Zimbabwe onboarding doc.

## Known limitations

- Prices are tax-inclusive as set by merchants; BukkaPay does not compute tax.
- No FX at checkout: the buyer pays from the wallet in the product's currency.
- Plan changes apply at the next renewal (no proration).
- Refunds are full refunds.
