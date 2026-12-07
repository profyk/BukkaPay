"""Database guards and reporting views for trade compliance (migration 0075 and the test schema).

Guards (FICA record keeping, 5 years; nothing is deleted):
* kyc_kyb_records, beneficial_owners, trade_documents, trade_payments, consent_records: no DELETE
  (an owner leaving is `removed_at`, a consent withdrawn is `withdrawn_at`).
* trade_payment_events: append-only (the permanent review log).
* a reviewed trade payment keeps its reviewer, time and note.

Views (the names the regulator-facing exports use, over the real tables; no second copy of any data):
* ledger_transactions     trade payments with their journal entry, parties, corridor, BoP code and escrow state
* aml_alerts_register     the aml_alerts table
* popia_compliance_logs   consents, data subject requests and security compromises in one log
"""

FUNCTIONS = [
    r"""
CREATE OR REPLACE FUNCTION tc_no_delete() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION '% records cannot be deleted (FICA record keeping)', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION tc_append_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION tc_review_kept() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF OLD.reviewed_at IS NOT NULL AND (NEW.reviewed_at IS DISTINCT FROM OLD.reviewed_at
        OR NEW.reviewed_by IS DISTINCT FROM OLD.reviewed_by OR NEW.review_note IS DISTINCT FROM OLD.review_note) THEN
        RAISE EXCEPTION 'A compliance review decision cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$""",
]

NO_DELETE = ("kyc_kyb_records", "beneficial_owners", "trade_documents", "trade_payments", "consent_records")

TRIGGERS: list[str] = []
for _t in NO_DELETE:
    TRIGGERS += [f"DROP TRIGGER IF EXISTS {_t}_no_delete ON {_t}",
                 f"CREATE TRIGGER {_t}_no_delete BEFORE DELETE ON {_t} FOR EACH ROW EXECUTE FUNCTION tc_no_delete()"]
TRIGGERS += [
    "DROP TRIGGER IF EXISTS trade_payment_events_append_only ON trade_payment_events",
    "CREATE TRIGGER trade_payment_events_append_only BEFORE UPDATE OR DELETE ON trade_payment_events "
    "FOR EACH ROW EXECUTE FUNCTION tc_append_only()",
    "DROP TRIGGER IF EXISTS trade_payments_review_kept ON trade_payments",
    "CREATE TRIGGER trade_payments_review_kept BEFORE UPDATE ON trade_payments "
    "FOR EACH ROW EXECUTE FUNCTION tc_review_kept()",
]

VIEWS = [
    """
CREATE OR REPLACE VIEW ledger_transactions AS
SELECT coalesce(tp.journal_entry_id::text, tp.reference) AS tx_id,
       tp.reference                                    AS trade_reference,
       tp.from_card_id                                 AS debit_wallet_id,
       (tp.beneficiary_details ->> 'wallet_id')        AS credit_wallet_id,
       tp.amount, tp.currency, tp.amount_zar,
       'trade_' || tp.kind                             AS tx_type,
       tp.corridor, tp.bop_code, tp.invoice_ref,
       CASE tp.status WHEN 'held_in_escrow' THEN 'HELD_IN_ESCROW'
                      WHEN 'released_on_milestone' THEN 'RELEASED_ON_MILESTONE'
                      ELSE NULL END                    AS escrow_status,
       tp.status, tp.originator_details, tp.beneficiary_details, tp.aml_flag_status,
       je.reference AS journal_reference, je.posted_at, tp.created_at
FROM trade_payments tp LEFT JOIN journal_entries je ON je.id = tp.journal_entry_id
""",
    "CREATE OR REPLACE VIEW aml_alerts_register AS SELECT * FROM aml_alerts",
    """
CREATE OR REPLACE VIEW popia_compliance_logs AS
SELECT 'consent'::text AS log_type, c.id::text AS ref, c.user_id, c.kind, c.version AS detail,
       c.accepted_at AS occurred_at, CASE WHEN c.withdrawn_at IS NULL THEN 'given' ELSE 'withdrawn' END AS status
FROM consent_records c
UNION ALL
SELECT 'dsar', d.reference, d.user_id, d.kind, d.channel, d.received_at, d.status FROM dsar_requests d
UNION ALL
SELECT 'incident', i.reference, NULL::uuid, i.severity, i.title, i.detected_at, i.status FROM privacy_incidents i
""",
]

STATEMENTS = FUNCTIONS + TRIGGERS + VIEWS

DOWN = ["DROP VIEW IF EXISTS popia_compliance_logs", "DROP VIEW IF EXISTS aml_alerts_register",
        "DROP VIEW IF EXISTS ledger_transactions"] + \
    [f"DROP TRIGGER IF EXISTS {t}_no_delete ON {t}" for t in NO_DELETE] + [
    "DROP TRIGGER IF EXISTS trade_payment_events_append_only ON trade_payment_events",
    "DROP TRIGGER IF EXISTS trade_payments_review_kept ON trade_payments",
    "DROP FUNCTION IF EXISTS tc_no_delete()", "DROP FUNCTION IF EXISTS tc_append_only()",
    "DROP FUNCTION IF EXISTS tc_review_kept()",
]
