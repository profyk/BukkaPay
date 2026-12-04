# Zimbabwe: Paynow collections

**Status: built and tested, switched off.** Nothing routes to Paynow until the owner completes the steps below.

## What it does

| Use | Methods | Code |
|---|---|---|
| Wallet top-ups (customers living in Zimbabwe, into their USD wallet) | EcoCash, OneMoney, InnBucks, O'mari (approve on phone); card / Zimswitch on Paynow's page | `POST /api/wallet/topup/paynow` |
| Payment links and contribution campaigns (USD) on pay.bukkapay.com | same | `POST /api/payment-links/{id}/pay-paynow` |
| Payouts / withdrawals | **Not available**: Paynow documents no payout API. Zimbabwe payouts stay on the `zim_momo` slot (mock). | — |

- Client: `backend/app/integrations/paynow.py`, written from Paynow's developer docs (initiate transaction,
  express checkout, status update, polling, generating/validating hash, test mode). The hash rule is checked
  against the docs' own example in `tests/test_paynow.py`.
- Service: `backend/app/payments/paynow_service.py`. A payment is recorded before Paynow is called; money is
  credited only after Paynow's signed status says **Paid**, confirmed by polling the pollurl stored at the start,
  with the amount recorded at the start (a different amount → review). "Awaiting Delivery"/"Delivered"
  (money held by Paynow) → review, never credited automatically. Payments that arrive for a link that has
  closed meanwhile → review (refund through Paynow). A worker polls pending payments every 2 minutes; no
  answer within 24 hours → failed.
- Ledger: `Dr clearing:paynow:USD` → wallet (less the `deposit` fee rule) or the link's normal settlement
  (contribution fee, merchant fee…). Reconcile the clearing account against Paynow's settlement report.
- Webhook (result URL): `https://api.bukkapay.com/api/webhooks/paynow`.

## Switching it on (owner)

1. In Paynow, create an integration (Settings → Integrations) for the BukkaPay merchant account and enable
   the methods you want (EcoCash, OneMoney, InnBucks, O'mari, Visa/Mastercard, Zimswitch). Confirm with Paynow
   that the integration is **USD** (Paynow's docs don't say how currency is chosen).
2. On Railway (API **and** worker) set: `PAYNOW_MODE=test` (only outside production) or `live`,
   `PAYNOW_INTEGRATION_ID`, `PAYNOW_INTEGRATION_KEY`, and for test mode `PAYNOW_AUTH_EMAIL` (the Paynow
   login email: Paynow requires it in test mode). Production refuses `test` mode on purpose.
   Never paste the key anywhere else.
3. Test on staging with Paynow's test numbers: 0771111111 (success), 0772222222 (delayed success),
   0773333333 (cancelled), 0774444444 (insufficient balance). Then "Request to be Set Live" in Paynow
   (they check for a successful test payment).
4. Admin → Network → Providers → **Paynow (Zimbabwe)**: status `active`; Zimbabwe coverage `live`
   (capabilities `collect_mobile_money`, `collect_card`; currency USD).
5. Admin → Features → `provider.zimbabwe_psp` → live (danger code + reason).
6. Optional: Admin → Fees → `deposit` rule for Zimbabwe (none = free top-ups).
7. Reconcile the first day's Paynow settlement against `clearing:paynow:USD` before raising limits.

## Still to confirm with Paynow

- Currency per integration (USD vs ZiG) and settlement account/timing.
- Refund process for payments that land in review.
- Whether a payout / disbursement product exists for BukkaPay's licence category.
