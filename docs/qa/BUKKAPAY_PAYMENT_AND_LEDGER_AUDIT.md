# Payment and ledger audit (checkpoint 1, 2026-12-04)

## Ledger design (verified)

- Double-entry, append-only journal (`journal_entries` / `journal_lines`); every posting goes through
  `app/ledger/posting.post`, which refuses unbalanced legs; the **database** also rejects unbalanced lines and
  direct balance writes (triggers), and each entry is HMAC-sealed (tamper detection).
- Balances (`ledger_accounts.balance`, `wallet_cards.balance`, contribution escrow) are projections maintained
  only by postings; Decimal arithmetic, 2 dp (`LedgerAmount`), no floats.
- Reversals are new entries (`reverses_entry_id`), never edits.
- Concurrency: row locks on the accounts touched; existing test `test_concurrent_transfers_cannot_overspend`.
- Idempotency: `Idempotency-Key` middleware on every mutating request + ledger-level guards; provider events
  stored once per event id.

## Whole-ledger invariants (executed)

Run over every posting made by the full suite (all money flows: top-ups, transfers, payment links, merchant
payments, marketplace sales/refunds, subscriptions, contributions, payouts, cards, FX, fees, Paynow…).
Now a permanent test (`backend/tests/test_zz_ledger_invariants.py`, runs last).

| # | Invariant | Result |
|---|---|---|
| 1 | Every entry balances per currency | 0 violations |
| 2 | Each line has exactly one positive side | 0 |
| 3 | Line currency = account currency | 0 |
| 4 | Stored account balance = sum of its lines (normal side) | 0 |
| 5 | No negative balance where not allowed | 0 |
| 6 | Wallet balance = its ledger account | 0 |
| 7 | Every entry has ≥ 2 lines | 0 |
| 8 | Reversals point at real entries | 0 |
| 9 | No entry reversed twice | 0 |
| 10 | No journal entry credits two funding requests | 0 |
| 11 | Every completed top-up has its ledger entry | 0 |
| 12 | Books balance per currency (A + E = L + Eq + R) | 0 |
| 13 | No amount beyond 2 decimals | 0 |

Snapshot when first run: 466 entries, 1,112 lines, 332 accounts, 861 wallets.

## Who does what (providers)

| Flow | Provider | Code | Status |
|---|---|---|---|
| Wallet top-up / withdrawal ZA, BW | Yellow Card (on/off-ramp, USD float custody) | `app/payments/yellowcard_service.py`, `app/integrations/yellowcard.py` | Built; env-gated (`YELLOWCARD_ENV`) |
| Wallet top-up, link & contribution payments ZW | Paynow (EcoCash, OneMoney, InnBucks, O'mari, card) | `app/integrations/paynow.py`, `app/payments/paynow_service.py` | Built, **off** until keys + activation |
| Card issuing & card spend (JIT auth, clearing, reversal, refund) | Rain | `app/cards/rain.py`, `app/api/card_webhooks.py` | Built; live calls await Rain API access |
| Payment-link card checkout | Acquirer adapter (sandbox in dev, off in prod until contracted) | `app/payments/acquiring.py` | Sandbox only |
| Cross-border / merchant payouts | Yellow Card, Onafriq, ZW momo slot | `app/payouts/*`, `app/payments/merchant_payouts.py` | Mock outside production where not contracted |
| Bank EFT (legacy) | Stitch | `app/services/stitch_service.py` | **Retired** (replaced by Yellow Card) — endpoints remain, refuse when unconfigured |

## Rules checked in code and tests

- Success is booked only from authenticated provider confirmations (signed webhooks / polled status), never from
  redirect parameters (`test_topup_callback_ignores_redirect_params`, Paynow tests).
- Amount mismatches go to **review**, never auto-credited (Stitch, Yellow Card, Paynow tests).
- Failed provider payouts restore the wallet; timeouts keep funds pending, not lost (tests).
- Payments arriving for links that closed meanwhile → review (Paynow test).
- Fees come from fee rules, shown before confirmation; refunds return the fee in proportion (tests add up exactly).

## Not verified (needs access)

- Real provider sandboxes (Yellow Card, Rain, Paynow test mode, BulkSMS): tests use signed fakes built from the
  providers' documentation. Credentials needed to run against the real sandboxes.
- Reconciliation against real provider settlement files (no files available).
- Production ledger: invariants were run on the test database, not production (no production DB access here).
  To check production, use the **read-only** script with a read-only database user:
  `DATABASE_URL=postgresql://<readonly-user>@<host>/<db> python backend/scripts/check_ledger_invariants.py`
  (SELECTs only, inside a READ ONLY transaction).
  **Never point pytest at production: the test setup drops and recreates every table.**
