"""Trade compliance: kyc_kyb_records (tiers, corporate limits, SARB allowances), beneficial_owners, bop_codes,
trade_payments + trade_payment_events (gate, EDD review log), trade_documents (invoices, customs tracker),
consent_records; views ledger_transactions / aml_alerts_register / popia_compliance_logs; guards
(app.db.trade_compliance_guard). compliance_exports gains the audit_bundle, rmcp and popia_paia_pack kinds.
Additive; RLS on.

BoP categories are NOT seeded as usable: the four examples from the product brief are added unverified, and the
compliance team verifies (or corrects) each against the Authorised Dealer's BoP reporting manual before use.

Revision ID: 0075_trade_compliance
Revises: 0074_regulatory_registers
Create Date: 2026-12-07
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import rls, trade_compliance_guard

revision: str = '0075_trade_compliance'
down_revision: Union[str, None] = '0074_regulatory_registers'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
JSONB = postgresql.JSONB()
TS = sa.DateTime(timezone=True)
GEN = sa.text("gen_random_uuid()")
NOW = sa.text("now()")
ZAR = sa.Numeric(18, 2)
KINDS = ("commercial_invoice", "proforma_invoice", "bill_of_lading", "airway_bill", "sars_sad500", "source_of_funds",
         "tcs_pin", "cipc_registration", "tax_registration", "customs_code", "bank_proof", "director_id",
         "proof_of_address", "other")


def upgrade() -> None:
    op.create_table(
        "kyc_kyb_records",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("subject_type", sa.String(8), nullable=False),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=True, unique=True),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=True, unique=True),
        sa.Column("tier", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("id_verification_status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("liveness_status", sa.String(12), nullable=False, server_default="not_done"),
        sa.Column("residential_address_enc", sa.Text(), nullable=True),
        sa.Column("address_document_id", UUID, nullable=True),
        sa.Column("address_verified_at", TS, nullable=True),
        sa.Column("source_of_funds", sa.Text(), nullable=True),
        sa.Column("source_of_funds_document_id", UUID, nullable=True),
        sa.Column("source_of_funds_verified_at", TS, nullable=True),
        sa.Column("sars_tax_number", sa.String(20), nullable=True),
        sa.Column("sars_customs_code", sa.String(20), nullable=True),
        sa.Column("cipc_registration_number", sa.String(30), nullable=True),
        sa.Column("cipc_verified_at", TS, nullable=True),
        sa.Column("bank_proof_document_id", UUID, nullable=True),
        sa.Column("tcs_pin_enc", sa.Text(), nullable=True),
        sa.Column("tcs_pin_verified_at", TS, nullable=True),
        sa.Column("tcs_pin_expires_on", sa.Date(), nullable=True),
        sa.Column("pre_approved_trade_limit_zar", ZAR, nullable=True),
        sa.Column("monthly_trade_limit_zar", ZAR, nullable=True),
        sa.Column("limits_set_by", sa.String(80), nullable=True),
        sa.Column("limits_set_at", TS, nullable=True),
        sa.Column("allowance_year", sa.Integer(), nullable=True),
        sa.Column("annual_sda_used_zar", ZAR, nullable=False, server_default="0"),
        sa.Column("annual_fia_used_zar", ZAR, nullable=False, server_default="0"),
        sa.Column("screening_status", sa.String(16), nullable=False, server_default="not_screened"),
        sa.Column("screened_at", TS, nullable=True),
        sa.Column("risk_rating", sa.String(6), nullable=False, server_default="medium"),
        sa.Column("risk_reason", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.Column("updated_at", TS, nullable=True),
        sa.CheckConstraint("subject_type IN ('user','merchant')", name="ck_kkr_subject"),
        sa.CheckConstraint("(subject_type = 'user') = (user_id IS NOT NULL AND merchant_id IS NULL) AND "
                           "(subject_type = 'merchant') = (merchant_id IS NOT NULL)", name="ck_kkr_subject_ids"),
        sa.CheckConstraint("tier BETWEEN 0 AND 3", name="ck_kkr_tier"),
        sa.CheckConstraint("risk_rating IN ('low','medium','high')", name="ck_kkr_risk"),
        sa.CheckConstraint("screening_status IN ('not_screened','clear','potential_match','match')",
                           name="ck_kkr_screening"),
        sa.CheckConstraint("pre_approved_trade_limit_zar IS NULL OR pre_approved_trade_limit_zar >= 0",
                           name="ck_kkr_limit"),
        sa.CheckConstraint("monthly_trade_limit_zar IS NULL OR monthly_trade_limit_zar >= 0", name="ck_kkr_monthly"),
    )

    op.create_table(
        "beneficial_owners",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("id_type", sa.String(12), nullable=False),
        sa.Column("id_number_enc", sa.Text(), nullable=False),
        sa.Column("nationality", sa.String(2), nullable=True),
        sa.Column("ownership_percent", sa.Numeric(5, 2), nullable=False),
        sa.Column("control_type", sa.String(12), nullable=False),
        sa.Column("is_director", sa.Boolean(), nullable=False),
        sa.Column("is_pep", sa.Boolean(), nullable=False),
        sa.Column("screening_status", sa.String(16), nullable=False),
        sa.Column("id_document_id", UUID, nullable=True),
        sa.Column("verified_at", TS, nullable=True),
        sa.Column("removed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("ownership_percent >= 0 AND ownership_percent <= 100", name="ck_bo_percent"),
        sa.CheckConstraint("screening_status IN ('not_screened','clear','potential_match','match')",
                           name="ck_bo_screening"),
    )
    op.create_index("ix_beneficial_owners_merchant_id", "beneficial_owners", ["merchant_id"])

    op.create_table(
        "bop_codes",
        sa.Column("code", sa.String(10), primary_key=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("advance_import", sa.Boolean(), nullable=False),
        sa.Column("verified", sa.Boolean(), nullable=False),
        sa.Column("verified_by", sa.String(80), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("direction IN ('outward','inward')", name="ck_bop_direction"),
    )
    bind = op.get_bind()
    ins = sa.text("INSERT INTO bop_codes (code, description, direction, advance_import, verified, active) "
                  "VALUES (:c, :d, :dir, :adv, false, true) ON CONFLICT DO NOTHING")
    for code, desc, direction, adv in (
            ("101", "Advance payment for imports (from the product brief — verify against the BoP manual)", "outward", True),
            ("103", "Payment for imported goods (from the product brief — verify against the BoP manual)", "outward", False),
            ("201", "Export proceeds (from the product brief — verify against the BoP manual)", "inward", False)):
        bind.execute(ins, {"c": code, "d": desc, "dir": direction, "adv": adv})

    op.create_table(
        "trade_payments",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("reference", sa.String(24), nullable=False, unique=True),
        sa.Column("payer_user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("payer_merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=True),
        sa.Column("kind", sa.String(14), nullable=False),
        sa.Column("settlement", sa.String(8), nullable=False),
        sa.Column("trade_invoice_reference", sa.String(24), nullable=True),
        sa.Column("payout_id", UUID, sa.ForeignKey("payouts.id"), nullable=True),
        sa.Column("escrow_contract_id", UUID, sa.ForeignKey("escrow_contracts.id"), nullable=True),
        sa.Column("journal_entry_id", UUID, sa.ForeignKey("journal_entries.id"), nullable=True),
        sa.Column("from_card_id", UUID, sa.ForeignKey("wallet_cards.id"), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("amount_zar", ZAR, nullable=False),
        sa.Column("corridor", sa.String(16), nullable=True),
        sa.Column("bop_code", sa.String(10), sa.ForeignKey("bop_codes.code"), nullable=True),
        sa.Column("invoice_ref", sa.String(80), nullable=True),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("originator_details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("beneficiary_details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("route", sa.String(12), nullable=True),
        sa.Column("route_reasons", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("required_documents", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("aml_flag_status", sa.String(12), nullable=False),
        sa.Column("allowance", sa.String(6), nullable=True),
        sa.Column("reviewed_by", sa.String(80), nullable=True),
        sa.Column("reviewed_at", TS, nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("customs_due_at", TS, nullable=True),
        sa.Column("customs_status", sa.String(12), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("executed_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("kind IN ('domestic','cross_border')", name="ck_tp_kind"),
        sa.CheckConstraint("settlement IN ('instant','escrow')", name="ck_tp_settlement"),
        sa.CheckConstraint("status IN ('pending_documents','pending_edd_review','approved','held_in_escrow',"
                           "'released_on_milestone','completed','rejected','failed','cancelled')", name="ck_tp_status"),
        sa.CheckConstraint("aml_flag_status IN ('clear','flagged','escalated')", name="ck_tp_aml"),
        sa.CheckConstraint("kind = 'domestic' OR bop_code IS NOT NULL OR status IN ('pending_documents','cancelled')",
                           name="ck_tp_bop"),
        sa.CheckConstraint("amount > 0 AND amount_zar >= 0", name="ck_tp_amount"),
    )
    op.create_index("ix_trade_payments_payer_user_id", "trade_payments", ["payer_user_id"])
    op.create_index("ix_trade_payments_status", "trade_payments", ["status", "created_at"])

    op.create_table(
        "trade_payment_events",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("trade_payment_id", UUID, sa.ForeignKey("trade_payments.id"), nullable=False),
        sa.Column("event", sa.String(30), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("details", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
    )
    op.create_index("ix_trade_payment_events_trade_payment_id", "trade_payment_events", ["trade_payment_id"])

    op.create_table(
        "trade_documents",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("merchant_id", UUID, sa.ForeignKey("merchants.id"), nullable=True),
        sa.Column("trade_payment_id", UUID, sa.ForeignKey("trade_payments.id"), nullable=True),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("storage_ref", sa.Text(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("mime_type", sa.String(40), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=True),
        sa.Column("reference", sa.String(80), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("due_at", TS, nullable=True),
        sa.Column("received_at", TS, nullable=True),
        sa.Column("reminders_sent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("verified_by", sa.String(80), nullable=True),
        sa.Column("verified_at", TS, nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("status IN ('uploaded','awaiting','received','verified','rejected','overdue')",
                           name="ck_trade_documents_status"),
        sa.CheckConstraint("kind IS NULL OR kind IN (" + ",".join(f"'{k}'" for k in KINDS) + ")",
                           name="ck_trade_documents_kind"),
        sa.CheckConstraint("status IN ('awaiting','overdue','received') OR storage_ref IS NOT NULL", name="ck_trade_documents_file"),
    )
    op.create_index("ix_trade_documents_user_id", "trade_documents", ["user_id"])
    op.create_index("ix_trade_documents_trade_payment_id", "trade_documents", ["trade_payment_id"])
    op.create_index("ix_trade_documents_storage_ref", "trade_documents", ["storage_ref"])
    op.create_index("ix_trade_documents_due", "trade_documents", ["status", "due_at"])

    op.create_table(
        "consent_records",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("channel", sa.String(12), nullable=False),
        sa.Column("accepted_at", TS, nullable=False),
        sa.Column("withdrawn_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=NOW),
        sa.CheckConstraint("kind IN ('privacy_policy','terms','s72_cross_border','marketing')", name="ck_consent_kind"),
    )
    op.create_index("ix_consent_records_user_id", "consent_records", ["user_id"])
    # Existing customers' sign-up acceptance becomes their first consent records.
    op.execute("""
        INSERT INTO consent_records (user_id, kind, version, channel, accepted_at)
        SELECT u.id, k.kind, 'at-signup', 'app', u.terms_accepted_at
        FROM users u CROSS JOIN (VALUES ('terms'), ('privacy_policy')) AS k(kind)
        WHERE u.terms_accepted_at IS NOT NULL
    """)

    op.drop_constraint("ck_compliance_exports_kind", "compliance_exports", type_="check")
    op.create_check_constraint("ck_compliance_exports_kind", "compliance_exports",
                               "kind IN ('fica_pack','popia_register','goaml_xml','audit_bundle','rmcp','popia_paia_pack')")

    for stmt in trade_compliance_guard.STATEMENTS:
        op.execute(stmt)
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for stmt in trade_compliance_guard.DOWN:
        op.execute(stmt)
    # compliance_exports keeps the wider kind check: export records can't be deleted, so rows of the new kinds stay.
    for t in ("consent_records", "trade_documents", "trade_payment_events", "trade_payments", "bop_codes",
              "beneficial_owners", "kyc_kyb_records"):
        op.drop_table(t)
