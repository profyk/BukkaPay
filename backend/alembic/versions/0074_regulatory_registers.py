"""Regulatory registers: aml_alerts (FIC CTR/STR/SAR register + goAML filing), goaml_settings, dsar_requests,
privacy_incidents, cross_border_partners (POPIA s72) and compliance_exports (hashes + sign-off), with database
guards (app.db.regulatory_guard). Additive; RLS on.

The cross-border partner register starts with the providers BukkaPay's code sends personal information to, each
"pending_review": the Information Officer records where each one stores/processes data, the s72 ground and the
agreement. Nothing about their locations is assumed here.

Revision ID: 0074_regulatory_registers
Revises: 0073_biometric_pay_kyc_images
Create Date: 2026-12-07
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import regulatory_guard, rls

revision: str = '0074_regulatory_registers'
down_revision: Union[str, None] = '0073_biometric_pay_kyc_images'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()
TS = sa.DateTime(timezone=True)
GEN = sa.text("gen_random_uuid()")
NOW = sa.text("now()")

PARTNERS = [
    ("Smile ID (Smile Identity)", ["identity document images", "selfie and liveness video (biometric)",
                                   "ID number", "name"], "Identity verification (KYC)"),
    ("Supabase", ["account data", "identity document images (storage)", "authentication data"],
     "Database, authentication and private file storage hosting"),
    ("Railway", ["all personal information processed by the API (hosting)"], "Application hosting"),
    ("Vercel", ["website and web-app traffic", "IP addresses"], "Website and web application hosting"),
    ("Resend", ["email address", "email contents"], "Email delivery"),
    ("Apple Push Notification service / Google Firebase Cloud Messaging", ["device tokens", "notification text"],
     "Push notifications"),
    ("Yellow Card", ["name", "ID details", "transaction details", "bank or mobile-money details"],
     "Deposits, withdrawals and transfers abroad (payment rails)"),
    ("Rain", ["name", "ID details", "card transactions"], "Card issuing"),
    ("BulkSMS", ["phone number", "SMS contents"], "SMS one-time codes and notices"),
    ("Duffel", ["traveller names", "dates of birth", "contact details"], "Flight bookings"),
]


def upgrade() -> None:
    op.create_table(
        "aml_alerts",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(24), nullable=False, unique=True),
        sa.Column("report_type", sa.String(4), nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("rule", sa.String(60), nullable=True),
        sa.Column("risk_event_id", UUID, sa.ForeignKey("risk_events.id"), nullable=True),
        sa.Column("case_id", UUID, sa.ForeignKey("compliance_cases.id"), nullable=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=True),
        sa.Column("transactions", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("amount", sa.Numeric(18, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("aware_at", TS, nullable=False),
        sa.Column("due_at", TS, nullable=True),
        sa.Column("status", sa.String(14), nullable=False),
        sa.Column("indicators", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("action", sa.Text(), nullable=True),
        sa.Column("assigned_to", sa.String(80), nullable=True),
        sa.Column("decided_by", sa.String(80), nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("dismissal_reason", sa.Text(), nullable=True),
        sa.Column("xml_sha256", sa.String(64), nullable=True),
        sa.Column("xml_generated_at", TS, nullable=True),
        sa.Column("fic_reference", sa.String(80), nullable=True),
        sa.Column("filed_at", TS, nullable=True),
        sa.Column("filed_by", sa.String(80), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("report_type IS NULL OR report_type IN ('CTR','STR','SAR','TPR')", name="ck_aml_alerts_type"),
        sa.CheckConstraint("status IN ('open','reviewing','ready','filed','dismissed')", name="ck_aml_alerts_status"),
        sa.CheckConstraint("status <> 'dismissed' OR dismissal_reason IS NOT NULL", name="ck_aml_alerts_dismissal"),
        sa.CheckConstraint("status <> 'filed' OR (fic_reference IS NOT NULL AND report_type IS NOT NULL)",
                           name="ck_aml_alerts_filed"),
    )
    op.create_index("ix_aml_alerts_user_id", "aml_alerts", ["user_id"])
    op.create_index("ix_aml_alerts_status_due", "aml_alerts", ["status", "due_at"])

    op.create_table(
        "goaml_settings",
        sa.Column("key", sa.String(20), primary_key=True),
        sa.Column("values", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("xsd", sa.Text(), nullable=True),
        sa.Column("xsd_name", sa.String(200), nullable=True),
        sa.Column("updated_by", sa.String(80), nullable=True),
        sa.Column("updated_at", TS, nullable=True),
    )

    op.create_table(
        "dsar_requests",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(24), nullable=False, unique=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("requester_name", sa.Text(), nullable=False),
        sa.Column("requester_contact", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("received_at", TS, nullable=False),
        sa.Column("identity_verified_at", TS, nullable=True),
        sa.Column("due_at", TS, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("refusal_ground", sa.Text(), nullable=True),
        sa.Column("responded_at", TS, nullable=True),
        sa.Column("handled_by", sa.String(80), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("kind IN ('access','correction','deletion','objection','other')", name="ck_dsar_kind"),
        sa.CheckConstraint("status IN ('received','verifying','in_progress','completed','refused','withdrawn')",
                           name="ck_dsar_status"),
    )
    op.create_index("ix_dsar_requests_user_id", "dsar_requests", ["user_id"])

    op.create_table(
        "privacy_incidents",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(24), nullable=False, unique=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("detected_at", TS, nullable=False),
        sa.Column("occurred_at", TS, nullable=True),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("data_categories", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("affected_count", sa.Integer(), nullable=True),
        sa.Column("contained_at", TS, nullable=True),
        sa.Column("regulator_notified_at", TS, nullable=True),
        sa.Column("regulator_reference", sa.String(80), nullable=True),
        sa.Column("subjects_notified_at", TS, nullable=True),
        sa.Column("not_notified_reason", sa.Text(), nullable=True),
        sa.Column("root_cause", sa.Text(), nullable=True),
        sa.Column("remediation", sa.Text(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("reported_by", sa.String(80), nullable=True),
        sa.Column("closed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("severity IN ('low','medium','high','critical')", name="ck_privacy_incidents_severity"),
        sa.CheckConstraint("status IN ('open','contained','notified','closed')", name="ck_privacy_incidents_status"),
    )

    op.create_table(
        "cross_border_partners",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("countries", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("data_categories", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("s72_ground", sa.String(24), nullable=False),
        sa.Column("agreement_reference", sa.Text(), nullable=True),
        sa.Column("agreement_signed_on", sa.Date(), nullable=True),
        sa.Column("last_reviewed_on", sa.Date(), nullable=True),
        sa.Column("status", sa.String(14), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("role IN ('operator','third_party','joint')", name="ck_cbp_role"),
        sa.CheckConstraint("s72_ground IN ('adequate_law','binding_agreement','consent','contract_with_subject',"
                           "'contract_in_interest','benefit_of_subject','to_be_confirmed')", name="ck_cbp_ground"),
        sa.CheckConstraint("status IN ('pending_review','active','ended')", name="ck_cbp_status"),
    )

    op.create_table(
        "compliance_exports",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("files", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("manifest_sha256", sa.String(64), nullable=False),
        sa.Column("totals", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("generated_by", sa.String(80), nullable=False),
        sa.Column("generated_at", TS, nullable=False, server_default=NOW),
        sa.Column("signed_off_by", sa.String(80), nullable=True),
        sa.Column("signed_off_name", sa.Text(), nullable=True),
        sa.Column("signed_off_at", TS, nullable=True),
        sa.CheckConstraint("kind IN ('fica_pack','popia_register','goaml_xml')", name="ck_compliance_exports_kind"),
    )

    insert = sa.text("INSERT INTO cross_border_partners (name, role, countries, data_categories, purpose, s72_ground, "
                     "status) VALUES (:n, 'operator', '[]'::jsonb, CAST(:c AS jsonb), :p, 'to_be_confirmed', "
                     "'pending_review') ON CONFLICT (name) DO NOTHING")
    bind = op.get_bind()
    for name, cats, purpose in PARTNERS:
        bind.execute(insert, {"n": name, "c": json.dumps(cats), "p": purpose})

    for stmt in regulatory_guard.STATEMENTS:
        op.execute(stmt)
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for stmt in regulatory_guard.DOWN:
        op.execute(stmt)
    for t in ("compliance_exports", "cross_border_partners", "privacy_incidents", "dsar_requests", "goaml_settings",
              "aml_alerts"):
        op.drop_table(t)
