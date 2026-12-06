# Card top-ups and safeguarding across Southern Africa

Owner's decision (2026-12-05): **Access Bank** is the safeguarding bank (trust accounts) for Southern Africa
and **Ecobank** for West and East Africa (each where it's strongest); **Stitch** is the South African PSP (Instant EFT and cards); **DPO Pay** takes card top-ups in
Botswana and the rest of the region; **Yellow Card** stays for USD custody, FX and cross-border;
**Rain** stays the card issuer.

## Who does what

| Country | Safeguarding (trust account) | Bank top-ups | Card top-ups | Charge currency |
|---|---|---|---|---|
| South Africa | Access Bank South Africa | Stitch Instant EFT | Stitch (DPO Pay until Stitch cards are built) | ZAR |
| Botswana | Access Bank Botswana | Yellow Card (bank / mobile money) | DPO Pay | BWP |
| Namibia | Access Bank Namibia | (PSP to sign) | DPO Pay | USD until NAD wallets open |
| Zambia | Access Bank Zambia | (Onafriq / Cellulant to sign) | DPO Pay | USD until ZMW wallets open |
| Mozambique | Access Bank Mozambique | (PSP to sign) | (card acquirer to sign: DPO not confirmed) | — |
| Malawi | (bank to sign: no Access Bank) | (PSP to sign) | DPO Pay | USD until MWK wallets open |
| Lesotho, Eswatini, Angola | (bank to sign; Access in Angola) | (PSP to sign) | (acquirer to sign: DPO not confirmed) | — |
| Zimbabwe | (bank to sign: no Access Bank) | Paynow | DPO Pay, or Paynow's card page | USD |

**West and East Africa (Ecobank):** Nigeria, Ghana, Côte d'Ivoire, Senegal, Benin, Togo, Burkina Faso, Mali,
Niger, Guinea-Bissau, Guinea, Sierra Leone, Liberia, Gambia, Cabo Verde; Kenya, Uganda, Tanzania, Rwanda,
Burundi, South Sudan (migration 0070, `prospect` until each trust account is open and the country unlocked).

**DPO Pay** (Network International) is used only where it holds a licence and operates: South Africa
(backup to Stitch), Botswana, Namibia, Zambia, Malawi, Zimbabwe, Kenya, Uganda, Tanzania, Rwanda, Ghana,
Nigeria, Côte d'Ivoire, Ethiopia and Mauritius (migration 0072). The first acquirer live in a country is used.

A country gets a local-currency wallet only when its trust account is open:
`LOCAL_WALLET_COUNTRIES=ZA:ZAR,BW:BWP` today; add `NA:NAD`, `ZM:ZMW`, `MZ:MZN` as each opens. Until then
card top-ups there go to the USD core wallet.

## Card payments on payment links and invoices

The same acquirers take card payments on the public pay page (pay.bukkapay.com) for personal and merchant
links. `ACQUIRER_ENV=live` (with `CARD_TOPUP_MODE=live`): the link owner's country picks the acquirer, the
link's currency must be one it takes, and its coverage must be live. The payer goes to the acquirer's page,
comes back to `pay.bukkapay.com/<link>?checkout=CHK-…`, and the payment is booked only after we confirm it
with the acquirer (`/api/webhooks/acquirer/{acquirer}` only triggers that check). The money waits in the same
`clearing:<acquirer>:<CCY>` account as card top-ups, so one settlement statement clears both.

## Card top-up flow

1. Customer (KYC approved) enters an amount → `POST /api/wallet/topup/card`. We fix the amount, currency
   and wallet server-side, then open the acquirer's hosted page (3-D Secure). Card numbers never reach us.
2. The browser return (`/api/card-topup/return`) and the acquirer's notification
   (`/api/webhooks/card-topup/{acquirer}`) only trigger a server-side check with the acquirer. The worker
   also polls pending top-ups every 2 minutes; unpaid checkouts fail after 2 hours.
3. Paid, same amount and currency, name and card checks pass → wallet credited once.

## Fraud controls

| Control | Default | Setting |
|---|---|---|
| ID verification required | KYC approved | — |
| Daily card top-ups, new customer | USD 100 | `CARD_TOPUP_NEW_CARD_DAILY_USD` |
| Daily card top-ups, card older than 7 days | USD 1,000 | `CARD_TOPUP_DAILY_USD`, `CARD_TOPUP_NEW_CARD_DAYS` |
| Cardholder name matches verified name | else review | — |
| Different cards per 30 days | 3, else review | `CARD_TOPUP_MAX_CARDS_30D` |
| Hold before card money can leave BukkaPay | 72 h new card / 24 h known card | `CARD_TOPUP_HOLD_HOURS_NEW_CARD`, `CARD_TOPUP_HOLD_HOURS` |

Held money can be spent at once (Visa card, QR, merchants). It can't be withdrawn, cashed out at an agent,
sent to another user, sent abroad, put in a claim link, or converted to the other wallet until the hold
ends (`funds.require(..., outbound=True)`, error code `funds_on_hold`).

Review (Admin → `GET /api/admin/card-topups?status=review`): credit or refund to the card
(`POST /api/admin/card-topups/{ref}/decision`). Chargebacks: `POST /api/admin/card-topups/{ref}/chargeback`
takes the money back from the wallet, flags the wallet and books any shortfall to
`expense:chargebacks:<CCY>`.

## Ledger

```
top-up      Dr clearing:<acquirer>:<CCY>   amount     Cr wallet  amount − fee   Cr revenue:deposit_fees  fee
settlement  Dr treasury:local_bank:<CCY>   net        Dr expense:rail_fees  acquirer fee
            Cr clearing:<acquirer>:<CCY>   gross      (acquirer pays into the Access Bank trust account)
chargeback  Dr wallet  what's there   Dr expense:chargebacks  rest   Cr clearing:<acquirer>:<CCY>  amount
```

Record each acquirer settlement (and Stitch Instant EFT settlements, acquirer `stitch`) with
`POST /api/admin/card-topups/settlements` — one posting per statement reference.

## Proof of reserve

Each Access Bank trust account is a custodian (migration 0069 seeds them as `prospect`, linked to their
country as `pending` primary). Record the daily statement balance in Admin → Treasury
(`POST /api/admin/treasury/custodian-balances`). Proof of reserve and the treasury check now count the
Access Bank balance (or `treasury:local_bank:<CCY>` until statements come in) next to Yellow Card for
local currencies. The daily job logs `safeguarding_statement_overdue` for any active Access Bank
custodian without a statement in 36 hours.

## Switching on, per country

1. Access Bank trust account open → custodian `active`, country link `active`, record first statement.
2. Acquirer contract signed → credentials on Railway (API **and** worker):
   - DPO Pay: `DPO_COMPANY_TOKEN`, `DPO_SERVICE_TYPE` (test with DPO's sandbox token first).
   - Stitch cards: build `StitchCardAcquirer` from Stitch's card API docs (TODO(vendor-docs)); it refuses until then.
   - Settlement account at the acquirer = the trust account.
3. `CARD_TOPUP_MODE=live`.
4. Admin → Network → Providers: provider `active`, the country's coverage `live`.
5. Set the card fee: an admin fee rule for product `deposit`, method `card` (acquirer cost is usually 2.5–3.5%).

## Admin console

Treasury & Finance → **Card Top-ups & Banks**: the review queue (credit / refund), chargebacks, recording
acquirer settlements, and each safeguarding bank's daily statement balance.

## Not built yet

- Stitch card API (vendor docs needed). Stitch Instant EFT works (`STITCH_WALLET_RAILS=true`).
- Access Bank / Ecobank statement APIs (host-to-host): statements are recorded by hand until then.
- Saved cards / one-tap repeat top-ups (needs acquirer tokenisation).
