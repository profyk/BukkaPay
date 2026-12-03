# BukkaPay ecosystem — implementation status

_Living document. Phases 1–3 (+ the merchant/admin parts of 4–5 for the marketplace) delivered 2026-12-03._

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
| Global payouts (merchant, multi-currency, beneficiaries, maker-checker) | ⏳ | Existing merchant payouts (Yellow Card) unchanged; flag `merchant.global_payouts` coming soon |
| Developer platform upgrades (scoped/test keys, request logs, delivery history, admin replay, subscription APIs) | ⏳ | Existing keys/webhooks/checkout-link API unchanged; new webhook events added |
| Website pages (Marketplace, Subscriptions, Global Payments, Developers, For Businesses) | ⏳ | |
| Fees | ✅ | Admin fee rules `marketplace_sale`, `subscription_charge` (no rule = no fee); merchant pays the fee out of the sale |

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

Danger code + reason: feature flag changes, seller/product reviews, admin subscription cancel.

Webhook events added: `order.paid`, `order.completed`, `payment.refunded`, `subscription.created|renewed|cancelled|payment_failed|expired`.

## Migrations

0059 `feature_flags` (seeded), 0060 marketplace & subscriptions (11 tables, categories seeded). Both additive,
RLS on, rehearsed (upgrade → downgrade → upgrade) and diffed against the models (identical).

## Environment variables

None new for these phases. (Zimbabwe PSP: `ZIM_MOMO_*`, see the onboarding checklist.)

## Known limitations

- Prices are tax-inclusive as set by merchants; BukkaPay does not compute tax.
- No FX at checkout: the buyer pays from the wallet in the product's currency.
- Plan changes apply at the next renewal (no proration).
- Refunds are full refunds.
