# Zimbabwe PSP — onboarding checklist

**Status: provider not selected. Nothing is live. Nothing in the code pretends otherwise.**

## Where it plugs in

The Zimbabwe slot already exists: `app/payouts/africa_rails.py::ZimMomoRail` (code `zim_momo`), env vars
`ZIM_MOMO_ENV` (`mock` | `sandbox` | `production`), `ZIM_MOMO_BASE_URL`, `ZIM_MOMO_INTEGRATION_ID`,
`ZIM_MOMO_INTEGRATION_KEY`, `ZIM_MOMO_WEBHOOK_SECRET`.

- `mock` works only outside production; in production the rail refuses with an honest "not connected" error.
- `sandbox`/`production` currently refuse too: the real calls are written only from the PSP's own documentation.
- The capability registry (`app/orchestration/registry.py`) lists it as: payouts to mobile money **mock only**,
  collections **not implemented**.
- Feature flag `provider.zimbabwe_psp` is **disabled** (Admin → Features).

When the PSP is chosen, its adapter replaces the body of `ZimMomoRail` (payouts) and adds a collection
(deposit) adapter. The env-var names may be renamed to the PSP's own terms in the same change; no other
module needs to know the provider.

## What we need from the PSP before writing a single request

| # | Item | Why |
|---|---|---|
| 1 | Signed contract naming the **permitted activities** (collections, payouts, refunds; USD and/or ZiG; customer vs merchant funds; who holds the funds) | Only approved transaction types are routed (registry + coverage) |
| 2 | Proof of the PSP's licence / RBZ authorisation and BukkaPay's role under it | Regulatory record (docs/compliance) |
| 3 | API documentation: base URLs (sandbox + production), authentication method, request/response schemas, error codes, idempotency rules, rate limits | No invented endpoints, payloads or auth |
| 4 | Webhook documentation: event types, **signature algorithm**, timestamp/replay rules, retry policy, source IPs | Signature check before any status change |
| 5 | Sandbox credentials and test numbers/accounts | Automated tests against the sandbox |
| 6 | Settlement model: prefunded float or net settlement, settlement currency, cut-off times, statement/report format | Ledger clearing accounts + reconciliation (`reconciliation_runs`) |
| 7 | Fees and FX (USD↔ZiG) with who sets the rate | Fee rules (`fee_schedules`) and FX quotes; disclosed before confirmation |
| 8 | Limits per transaction / day / KYC tier, and their KYC requirements | `transaction_limits` per KYC level |
| 9 | Refund and reversal process, dispute timelines | Refund states and customer notices |
| 10 | Production go-live checklist from the PSP | Mode switch `sandbox` → `production` |

## Turning it on (after 1–10)

1. Implement and test the adapter against the sandbox; update `IMPLEMENTATIONS["zim_momo"]` to `implemented`
   for exactly the capabilities that work.
2. Admin → Network → Providers: set the provider `active`, mode, `credentials_ref` (env-var **names** only) and
   its Zimbabwe coverage (capabilities + currencies) to `sandbox`, later `live`.
3. Set the env vars on Railway (API + worker).
4. Admin → Features: `provider.zimbabwe_psp` → live (danger code + reason).
5. Reconcile the first day's statement before raising limits.
