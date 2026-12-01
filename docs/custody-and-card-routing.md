# Custody, dual wallets and smart card routing

## Where client money sits

| Liability (ledger) | Backed by |
|---|---|
| LB wallets (ZAR, BWP) | Yellow Card local fiat custody (`treasury:yellowcard:ZAR/BWP`) |
| IB wallets (USD) | Yellow Card USDC/USDT custody (`treasury:yellowcard:USD`) + Rain pooled collateral (`treasury:rain_usdc:USD`) |

Rain holds **no** customer balances: only a pooled USDC settlement collateral sized at
`RAIN_COLLATERAL_TARGET_PCT` (15%) of USD liabilities.

## Two wallets per customer

Every personal customer gets `core_usd` (**IB**, funds the Rain card) and, in South Africa /
Botswana, `local_sub` (**LB**, ZAR / BWP). Yellow Card deposits land in LB
(`YELLOWCARD_DEPOSIT_AUTO_CONVERT=false`); customers move LB ⇄ IB at the live rate with the
fee on top (`/api/wallets/move-currency`). Combined view: `GET /api/wallets/portfolio`.

## One card, smart routing (`app/cards/routing.py`)

Rain JIT webhook: `POST /api/v1/webhooks/rain/authorize` (also `/webhooks/rain/authorize`).
Idempotent on the authorization id; locks the card, then IB, then LB (`SELECT … FOR UPDATE`).

* **Case A, local swipe** (merchant currency = LB currency, priority `local_first`): LB pays the
  local amount 1:1 at the network's own rate (no FX fee). Short → LB gives what it has, IB
  covers the rest at our rate + spread.
* **Case B, USD / foreign swipe** (or priority `usd_first`): IB first. Short → LB covers the
  USD shortfall at our rate + spread, plus a `CARD_FX_BUFFER_PCT` (1.5%) buffer that is held
  and returned at clearing.
* Combined short, or auto-FX off and the first wallet short → `insufficient_funds`.

Card settings (`PATCH /api/issued-cards/{id}/controls`, PIN): `autoFx`, `priority`.

Clearing (`/clearing`) captures each wallet's share at the locked rate, releases unused holds and
the buffer, and books the spread to `revenue:fx:USD`. Anything cleared above the authorization
comes from IB (else a card overdraft). Reversal (`/reversal`) releases both holds; refunds
(`/refund`, with `authorizationId`) go back to each wallet exactly as it paid.

## Rain collateral rebalancer (`app/services/treasury_sync.py`)

The worker runs every 10 minutes: USD liabilities vs. Rain collateral vs. Yellow Card custody.

* Rain below `RAIN_COLLATERAL_MIN_RATIO` (30%) of target → top-up to target.
  `TREASURY_REBALANCE_MODE=alert` (default) logs a `pending` instruction with amount, address
  and network; an admin sends USDC from the Yellow Card portal and clicks **Mark sent** in
  Admin → Treasury, which books it. `auto` sends by itself once Yellow Card's stablecoin
  transfer API is connected for our account (mock mode only until then).
* Liabilities above custody in any currency → `alert`.
* Balances: latest custodian snapshot for "Yellow Card" / "Rain" (statement or API), else our
  ledger book figure.

Admin: Treasury → **Custody & Rain collateral** (Rebalance now and Mark sent need the danger code).

## Merchant payouts

Merchants withdraw through Yellow Card too (`app/payments/merchant_payouts.py`): the bank list comes from
Yellow Card for the merchant's country, the payout is held (`payout:holds`) until the `SEND.*` webhook settles
it (fee → `revenue:withdrawal_fees`) or returns it to the merchant. Stitch is only a fallback where Yellow
Card isn't live.

## Ledger security

* Journal tables are append-only (DB triggers); balances only change through postings.
* Every entry is sealed with an HMAC (`app/ledger/seal.py`, `LEDGER_SEAL_KEY`): rows edited or inserted
  outside the API — even with triggers disabled — fail verification.
* `POST /api/admin/ledger/integrity` (Admin → Ledger → Verify) and the daily job check seals, that every
  entry balances, and that every cached balance equals its postings.
* Admin → Ledger shows the money map: customer money (IB / LB), Yellow Card custody, Rain float, profits,
  in-flight holds, partner payables, and flows (deposits, withdrawals, local / abroad, card in-store /
  online / ATM, merchant payments, LB ⇄ IB moves).
