# Regulatory reporting (FICA and POPIA)

Admin → Risk & Governance. Compliance roles only (`compliance.view` to read, `compliance.manage` to act).
Customer- and merchant-support roles never see these pages (tipping-off, FICA s29).

## FIC reports (goAML) — Download 5

The **aml_alerts register** collects everything that may need a report to the Financial Intelligence Centre:

| Source | Becomes |
|---|---|
| A single cash transaction at an agent **in excess of R49 999.99** | a **CTR** alert (FICA s28), due in 3 days |
| Cash that only exceeds the threshold when the day's transactions are added up, structuring, cash cycling | a high-priority alert, type undecided (possible **STR**) |
| Any high-severity transaction-monitoring rule | an alert, type undecided |
| A compliance officer | a manual alert (customer + transaction references) |

Rules applied, from FIC Guidance Notes 5C (CTR) and 4B (STR/SAR):

- CTRs are per transaction, cash portion only, never aggregated. Aggregation is an STR question.
- STR / SAR deadline: 15 days excluding weekends and public holidays. CTR: 3 days (the earlier of the
  regulation's "three days" and the FAQ's "three business days").
- "Reason" and "Action" are required; a mandatory particular that isn't held is sent as "not obtained".
- A person is never on both the "from" and "to" side: money moves between the customer and their wallet account.
- SAR = suspicious activity without a completed transaction (attempted / aborted); STR = completed transactions.

### One-time setup (before the first file)

1. Get from the FIC (goAML portal, or the compliance contact centre, 012 641 6000):
   - your **reporting entity (org) id** and branch;
   - the **goAML XSD** (XML schema) the FIC validates uploads against;
   - the **lookup code lists**: transaction modes, funds types, identification types, account types, gender,
     address and phone types, and the indicator list.
2. Admin → FIC reports → goAML settings: fill in the JSON (org id, reporting person, address, codes, indicators)
   and upload the XSD. The page lists anything still missing.

Until the XSD is uploaded, files can be generated as drafts but can't be marked "ready".

### Filing

1. Open the alert, choose the type, write the reason and the action, tick indicators, Save.
2. **Generate goAML XML**: every problem is listed (missing particulars, settings, FIC schema errors).
   When there are none, download the XML and upload it on the goAML portal.
3. Record the FIC's report reference ("Uploaded the XML", or "Filed via web form" if typed in directly).
   A filed alert is frozen by the database. Not reportable? Dismiss it with a written reason (kept).

## Regulatory exports — Downloads 3 and 4

- **FICA pack**: `cross_border_transactions.csv`, `internal_ledger_reconciliation.csv`,
  `aml_str_ctr_register.csv`, `compliance_attestation_summary.pdf`, `SHA256SUMS.txt`.
- **POPIA register**: `consent_log.csv`, `cross_border_disclosures.csv`, `dsar_log.csv`, `incident_log.csv`,
  `kyc_access_log.csv`, `popia_register_summary.pdf`, `SHA256SUMS.txt`.

Each export is recorded with the SHA-256 of every file. Verify a download with `sha256sum -c SHA256SUMS.txt`.
The officer then **signs off** the export against its manifest hash (once, permanently); the summary PDF can be
re-downloaded with the sign-off printed in it.

The reconciliation file's "position" rows compare wallet balances, ledger account balances and the sum of ledger
lines at export time; any difference is a finding.

## POPIA register

- **Data subject requests** (s23–s25): 30-day deadline; identity must be verified before answering; a refusal
  needs its legal ground (e.g. FICA requires identity and transaction records to be kept for 5 years).
- **Security compromises** (s22): can't be closed without the notification dates (Information Regulator and the
  people affected) or the reason notification wasn't required, plus root cause and remediation.
- **Cross-border partners** (s72): seeded with the providers BukkaPay sends personal information to, all
  "pending review". For each, record the countries, the s72 ground and the agreement; only then can it be active.

Registers can't be deleted (database guards, `app/db/regulatory_guard.py`).
