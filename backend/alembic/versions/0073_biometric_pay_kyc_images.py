"""Confirm payments with Face ID / fingerprint (biometric_payment_keys), and identity-verification records kept
to FICA / POPIA rules (kyc_submissions, kyc_documents, kyc_access_log, with database guards from
app.db.kyc_guard). Additive; RLS on.

Existing verified customers get a kyc_submissions row from their current users.kyc_* fields (method manual),
so every customer's CDD record lives in one place from now on (ID numbers encrypted).

Revision ID: 0073_biometric_pay_kyc_images
Revises: 0072_dpo_footprint
Create Date: 2026-12-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db import kyc_guard, rls

revision: str = '0073_biometric_pay_kyc_images'
down_revision: Union[str, None] = '0072_dpo_footprint'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)
GEN = sa.text("gen_random_uuid()")


def upgrade() -> None:
    op.create_table(
        "biometric_payment_keys",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.Column("last_used_at", TS, nullable=True),
        sa.Column("revoked_at", TS, nullable=True),
        sa.Column("revoked_reason", sa.String(40), nullable=True),
    )
    op.create_index("ix_biometric_payment_keys_user_id", "biometric_payment_keys", ["user_id"])

    op.create_table(
        "kyc_submissions",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("product", sa.String(40), nullable=True),
        sa.Column("country", sa.String(2), nullable=True),
        sa.Column("document_type", sa.String(20), nullable=True),
        sa.Column("document_number_enc", sa.Text(), nullable=True),
        sa.Column("full_name", sa.Text(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("provider_job_id", sa.String(80), nullable=True, unique=True),
        sa.Column("provider_status", sa.String(20), nullable=True),
        sa.Column("provider_reason", sa.Text(), nullable=True),
        sa.Column("provider_result", postgresql.JSONB(), nullable=True),
        sa.Column("consent_version", sa.String(20), nullable=False),
        sa.Column("consent_at", TS, nullable=False),
        sa.Column("submitted_at", TS, nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("decided_by", sa.String(80), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("retain_until", TS, nullable=True),
        sa.Column("legal_hold", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("legal_hold_reason", sa.Text(), nullable=True),
        sa.Column("purged_at", TS, nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("method IN ('manual','smileid')", name="ck_kyc_submissions_method"),
        sa.CheckConstraint("status IN ('started','pending','review','approved','rejected','superseded','expired')",
                           name="ck_kyc_submissions_status"),
    )
    op.create_index("ix_kyc_submissions_user", "kyc_submissions", ["user_id", "created_at"])
    op.create_index("ix_kyc_submissions_retention", "kyc_submissions", ["retain_until"],
                    postgresql_where=sa.text("purged_at IS NULL"))

    op.create_table(
        "kyc_documents",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("submission_id", UUID, sa.ForeignKey("kyc_submissions.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("storage_ref", sa.Text(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("mime_type", sa.String(40), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
        sa.Column("purged_at", TS, nullable=True),
        sa.CheckConstraint("source IN ('customer','smileid')", name="ck_kyc_documents_source"),
        sa.CheckConstraint("kind IS NULL OR kind IN ('document_front','document_back','selfie','liveness',"
                           "'provider_document','provider_selfie','provider_id_photo')", name="ck_kyc_documents_kind"),
        sa.CheckConstraint("(purged_at IS NULL) = (storage_ref IS NOT NULL)", name="ck_kyc_documents_purge"),
    )
    op.create_index("ix_kyc_documents_user_id", "kyc_documents", ["user_id"])
    op.create_index("ix_kyc_documents_submission_id", "kyc_documents", ["submission_id"])
    op.create_index("ix_kyc_documents_storage_ref", "kyc_documents", ["storage_ref"])

    op.create_table(
        "kyc_access_log",
        sa.Column("id", UUID, primary_key=True, server_default=GEN),
        sa.Column("admin_id", sa.String(80), nullable=False),
        sa.Column("user_id", UUID, nullable=False),
        sa.Column("submission_id", UUID, nullable=True),
        sa.Column("document_id", UUID, nullable=True),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("ip", sa.String(64), nullable=True),
        sa.Column("created_at", TS, nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_kyc_access_log_user_id", "kyc_access_log", ["user_id"])

    # Existing submissions become records (their consent was the KYC screen at the time: version "legacy").
    # ID numbers are encrypted on the way in (app.core.crypto, CARD_DATA_KEY).
    from app.core import crypto

    bind = op.get_bind()
    rows = bind.execute(sa.text("""
        SELECT u.id, u.residence_country, u.kyc_document_type::text AS doc_type, u.kyc_document_number,
               u.kyc_full_name, u.kyc_status::text AS status, u.kyc_submitted_at, u.kyc_reviewed_at,
               u.kyc_rejection_reason, u.created_at, ca.retain_until
        FROM users u LEFT JOIN closed_accounts ca ON ca.user_id = u.id
        WHERE u.kyc_status::text <> 'not_submitted'
    """)).mappings().all()
    insert = sa.text("""
        INSERT INTO kyc_submissions (user_id, method, country, document_type, document_number_enc, full_name, status,
                                     consent_version, consent_at, submitted_at, decided_at, decided_by,
                                     decision_reason, retain_until)
        VALUES (:user_id, 'manual', :country, :doc_type, :number, :name, :status, 'legacy', :consent_at,
                :submitted_at, :decided_at, :decided_by, :reason, :retain_until)
    """)
    for r in rows:
        status = r["status"] if r["status"] in ("approved", "rejected") else "pending"
        bind.execute(insert, {
            "user_id": r["id"], "country": r["residence_country"], "doc_type": r["doc_type"],
            "number": crypto.encrypt(r["kyc_document_number"]) if r["kyc_document_number"] else None,
            "name": r["kyc_full_name"], "status": status,
            "consent_at": r["kyc_submitted_at"] or r["created_at"], "submitted_at": r["kyc_submitted_at"],
            "decided_at": r["kyc_reviewed_at"], "decided_by": "legacy" if r["kyc_reviewed_at"] else None,
            "reason": r["kyc_rejection_reason"], "retain_until": r["retain_until"],
        })
    for stmt in kyc_guard.STATEMENTS:
        op.execute(stmt)
    op.execute(rls.ENABLE)


def downgrade() -> None:
    for stmt in kyc_guard.DOWN:
        op.execute(stmt)
    op.drop_table("kyc_access_log")
    op.drop_table("kyc_documents")
    op.drop_table("kyc_submissions")
    op.drop_table("biometric_payment_keys")
