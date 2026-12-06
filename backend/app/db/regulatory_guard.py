"""Database guards for regulatory registers (migration 0074 and the test schema). See app.models.regulatory.

* aml_alerts can't be deleted (FICA record keeping); once filed with the FIC, an alert can't change at all.
* compliance_exports can't be deleted, and the only change allowed is the single sign-off (who / name / when).
* dsar_requests and privacy_incidents can't be deleted (POPIA accountability).
"""

FUNCTIONS = [
    r"""
CREATE OR REPLACE FUNCTION regulatory_no_delete() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION '% records cannot be deleted', TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION aml_alert_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF OLD.status = 'filed' THEN
        RAISE EXCEPTION 'A report filed with the FIC cannot be changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$""",
    r"""
CREATE OR REPLACE FUNCTION compliance_export_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF OLD.signed_off_at IS NOT NULL
       OR NEW.kind IS DISTINCT FROM OLD.kind OR NEW.files IS DISTINCT FROM OLD.files
       OR NEW.manifest_sha256 IS DISTINCT FROM OLD.manifest_sha256 OR NEW.totals IS DISTINCT FROM OLD.totals
       OR NEW.period_start IS DISTINCT FROM OLD.period_start OR NEW.period_end IS DISTINCT FROM OLD.period_end
       OR NEW.generated_by IS DISTINCT FROM OLD.generated_by OR NEW.generated_at IS DISTINCT FROM OLD.generated_at THEN
        RAISE EXCEPTION 'A compliance export record is fixed; only one sign-off can be added'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$""",
]

TRIGGERS = []
for _table in ("aml_alerts", "compliance_exports", "dsar_requests", "privacy_incidents"):
    TRIGGERS += [f"DROP TRIGGER IF EXISTS {_table}_no_delete ON {_table}",
                 f"CREATE TRIGGER {_table}_no_delete BEFORE DELETE ON {_table} "
                 "FOR EACH ROW EXECUTE FUNCTION regulatory_no_delete()"]
TRIGGERS += [
    "DROP TRIGGER IF EXISTS aml_alerts_guard ON aml_alerts",
    "CREATE TRIGGER aml_alerts_guard BEFORE UPDATE ON aml_alerts FOR EACH ROW EXECUTE FUNCTION aml_alert_guard()",
    "DROP TRIGGER IF EXISTS compliance_exports_guard ON compliance_exports",
    "CREATE TRIGGER compliance_exports_guard BEFORE UPDATE ON compliance_exports "
    "FOR EACH ROW EXECUTE FUNCTION compliance_export_guard()",
]

STATEMENTS = FUNCTIONS + TRIGGERS

DOWN = [f"DROP TRIGGER IF EXISTS {t}_no_delete ON {t}"
        for t in ("aml_alerts", "compliance_exports", "dsar_requests", "privacy_incidents")] + [
    "DROP TRIGGER IF EXISTS aml_alerts_guard ON aml_alerts",
    "DROP TRIGGER IF EXISTS compliance_exports_guard ON compliance_exports",
    "DROP FUNCTION IF EXISTS regulatory_no_delete()",
    "DROP FUNCTION IF EXISTS aml_alert_guard()",
    "DROP FUNCTION IF EXISTS compliance_export_guard()",
]
