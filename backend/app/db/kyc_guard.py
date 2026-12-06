"""Database guards for identity-verification records (migration 0073 and the test schema). See app.models.kyc.

* kyc_access_log is append-only.
* kyc_submissions and kyc_documents can never be deleted (FICA record keeping). The only way personal data
  leaves them is a purge, and a purge is refused unless the retention period is over and no legal hold is on.
* A purged row stays purged; a document's file reference, fingerprint and owner can't be rewritten.
"""

FUNCTIONS = [
    r"""
CREATE OR REPLACE FUNCTION kyc_append_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION kyc_submission_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Identity-verification records cannot be deleted (FICA); they are redacted after retention'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.purged_at IS NOT NULL AND NEW.purged_at IS DISTINCT FROM OLD.purged_at THEN
        RAISE EXCEPTION 'A purged record stays purged' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.purged_at IS NOT NULL AND OLD.purged_at IS NULL THEN
        IF OLD.legal_hold OR NEW.legal_hold THEN
            RAISE EXCEPTION 'Under legal hold: identity records cannot be purged' USING ERRCODE = 'check_violation';
        END IF;
        IF OLD.retain_until IS NULL OR OLD.retain_until > now() THEN
            RAISE EXCEPTION 'Retention period not over: identity records cannot be purged yet'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF OLD.retain_until IS NOT NULL AND (NEW.retain_until IS NULL OR NEW.retain_until < OLD.retain_until)
       AND OLD.purged_at IS NULL THEN
        RAISE EXCEPTION 'The retention period can be extended, not shortened' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION kyc_document_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE s RECORD;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Identity documents cannot be deleted (FICA); they are destroyed after retention'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.sha256 IS DISTINCT FROM OLD.sha256 OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.source IS DISTINCT FROM OLD.source
       OR (OLD.submission_id IS NOT NULL AND NEW.submission_id IS DISTINCT FROM OLD.submission_id)
       OR (NEW.storage_ref IS DISTINCT FROM OLD.storage_ref AND NEW.storage_ref IS NOT NULL) THEN
        RAISE EXCEPTION 'An identity document record cannot be rewritten' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.purged_at IS NOT NULL AND NEW.purged_at IS DISTINCT FROM OLD.purged_at THEN
        RAISE EXCEPTION 'A destroyed document stays destroyed' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.purged_at IS NOT NULL AND OLD.purged_at IS NULL THEN
        IF OLD.submission_id IS NULL THEN
            -- An upload never used in a submission: destroyed after the orphan period (app.kyc.records).
            IF OLD.created_at > now() - interval '1 day' THEN
                RAISE EXCEPTION 'Too recent to destroy' USING ERRCODE = 'check_violation';
            END IF;
        ELSE
            SELECT retain_until, legal_hold INTO s FROM kyc_submissions WHERE id = OLD.submission_id;
            IF s.legal_hold OR s.retain_until IS NULL OR s.retain_until > now() THEN
                RAISE EXCEPTION 'Retention period not over (or legal hold): this document cannot be destroyed yet'
                    USING ERRCODE = 'check_violation';
            END IF;
        END IF;
    END IF;
    RETURN NEW;
END
$fn$""",
]

TRIGGERS = [
    "DROP TRIGGER IF EXISTS kyc_access_log_append_only ON kyc_access_log",
    "CREATE TRIGGER kyc_access_log_append_only BEFORE UPDATE OR DELETE ON kyc_access_log "
    "FOR EACH ROW EXECUTE FUNCTION kyc_append_only()",
    "DROP TRIGGER IF EXISTS kyc_submissions_guard ON kyc_submissions",
    "CREATE TRIGGER kyc_submissions_guard BEFORE UPDATE OR DELETE ON kyc_submissions "
    "FOR EACH ROW EXECUTE FUNCTION kyc_submission_guard()",
    "DROP TRIGGER IF EXISTS kyc_documents_guard ON kyc_documents",
    "CREATE TRIGGER kyc_documents_guard BEFORE UPDATE OR DELETE ON kyc_documents "
    "FOR EACH ROW EXECUTE FUNCTION kyc_document_guard()",
]

STATEMENTS = FUNCTIONS + TRIGGERS

DOWN = [
    "DROP TRIGGER IF EXISTS kyc_access_log_append_only ON kyc_access_log",
    "DROP TRIGGER IF EXISTS kyc_submissions_guard ON kyc_submissions",
    "DROP TRIGGER IF EXISTS kyc_documents_guard ON kyc_documents",
    "DROP FUNCTION IF EXISTS kyc_append_only()",
    "DROP FUNCTION IF EXISTS kyc_submission_guard()",
    "DROP FUNCTION IF EXISTS kyc_document_guard()",
]
