# Sponsor-bank rail (ISO 20022)

BukkaPay pays bank-account payouts through its own sponsor bank with standard ISO 20022 files, so any bank that
accepts corporate credit-transfer files can be plugged in without bank-specific code: Access Bank, Ecobank, Standard
Bank, Absa, Nedbank, FNB and others accept these through their corporate portal or a host-to-host (SFTP) link.

| Message | Direction | Used for |
|---|---|---|
| pain.001.001.03 | BukkaPay → bank | the payment file: one debtor account, one currency, one payment per payout |
| pain.002.001.03 | bank → BukkaPay | status per payment: ACSC (settled) → paid, ACCP/ACTC/ACSP/PDNG → processing, RJCT → failed (refunded) |
| camt.053.001.02 | bank → BukkaPay | end-of-day statement: booked debits confirm payouts paid, returns (RtrInf) refund them, the closing balance becomes the bank's proof-of-reserve balance |

Our payout reference is the EndToEndId, so every status and statement line is matched to exactly one payout.

## How it works

1. A customer or merchant payout to a bank account in a country listed in `BANK_RAIL_COUNTRIES` is routed to the
   `bank` rail (`app.payouts.rails.code_for_country`). Mobile-wallet payouts stay on their own rails.
2. The payout engine takes the money into "payouts in transit" as for any rail, and the bank rail accepts it as
   **submitted** (nothing is sent from code).
3. Admin → Treasury & Finance → **Bank Payments** → *Create payment file* (danger code). Up to 500 waiting payouts in
   one currency go into a pain.001 file whose debtor is the active **payouts** account in that currency.
4. Download the XML and upload it to the bank (corporate portal now; host-to-host later).
5. Import the bank's **pain.002** and **camt.053** (danger code). Each file is applied once (sha256) through the
   payout engine's status events: paid settles to the bank rail's float, rejected/returned refund the sender in full,
   late or out-of-order statuses are refused and flagged in the audit log.
6. Statement closing balances are recorded as custodian statement balances, feeding proof of reserve
   (`app.integrations.access_bank`, `app.ledger.reserves`) instead of typing them in.

Files carry no DTDs or entities; any file that does is refused unread. Max 5 MB.

## Switching it on (owner, once a bank is signed)

1. Admin → Network → Custodians: the bank exists (Access Bank / Ecobank are pre-registered as prospects).
2. Admin → Bank Payments → *Add account*: purpose **payouts**, the currency, account number (or IBAN), BIC or branch
   code. Add the safeguarding (trust) account too so its statements update proof of reserve.
3. Confirm with the bank which file format version and upload channel they accept (pain.001.001.03 is the common
   one) and send them a test file from the sandbox.
4. Set `BANK_RAIL_COUNTRIES` (e.g. `ZA`) on the API and worker. Bank payouts to those countries now use the bank.

Code: `app/banking/iso20022.py`, `app/banking/service.py`, `app/payouts/bank_rail.py`, `app/api/admin/bank_rail.py`,
migration 0077, tests `tests/test_bank_rail.py`.

## Rail failover

Payout quotes try every rail that could carry the payout, best first (`app.payouts.rails.candidates`: sponsor bank,
the country's own connected rail, then `PAYOUT_RAIL`). A rail that is down, unconfigured or can't serve the corridor
is skipped at the quote, before any money moves. Once a payout has been sent, an unknown outcome is never moved to
another rail (that could pay twice): the outbox retries the same rail with the same idempotency key.

## Not yet

- Host-to-host (SFTP) upload and automatic status/statement pick-up: needs the bank's H2H specification and keys.
- Collections (money in) by bank transfer reconciled from camt.053 credits: statements already list them as
  unmatched; matching them to top-ups is a next step.
