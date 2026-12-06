"""Identity-verification records (customer due diligence), kept to FICA and POPIA rules.

kyc_submissions   one row per verification attempt (manual review or Smile ID), never deleted
kyc_documents     one row per image (document front/back, passport page, selfie, provider copies); the image
                  itself lives in the private storage bucket, only its reference and SHA-256 are here
kyc_access_log    every time staff open an identity image or record: who, when, which, why (append-only)

Rules (enforced in app.kyc.records and by the database, app.db.kyc_guard):
* FICA s22–s23: CDD records are kept while the customer relationship lasts and for at least 5 years after it
  ends (retain_until is set when the account closes) — longer while a legal hold is on (an FIC request or an
  investigation). Nothing is deleted before then; records can't be deleted at all, only redacted.
* POPIA s14: once the retention period is over the images are destroyed and the personal fields redacted
  (purged_at), leaving a de-identified tombstone. Uploads never attached to a submission are destroyed after
  KYC_ORPHAN_UPLOAD_DAYS.
* POPIA s26–s27 (special personal information: biometrics): processed because FICA requires it, with the
  customer's informed consent recorded per submission (consent_version, consent_at), including transfer to
  the verification partner (s72).
* POPIA s19: images are private, opened only through short-lived signed links, and every opening is logged.
* POPIA s23: the customer can see what is held (GET /api/kyc/records).
"""
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk


class KycSubmission(Base):
    __tablename__ = "kyc_submissions"

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"))
    method: Mapped[str] = mapped_column(String(10))            # manual | smileid
    product: Mapped[str | None] = mapped_column(String(40))    # smileid: biometric_kyc | document_verification
    country: Mapped[str | None] = mapped_column(String(2))
    document_type: Mapped[str | None] = mapped_column(String(20))
    document_number_enc: Mapped[str | None] = mapped_column(Text)  # app.core.crypto (ID numbers are personal data)
    full_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12))
    provider_job_id: Mapped[str | None] = mapped_column(String(80), unique=True)
    provider_status: Mapped[str | None] = mapped_column(String(20))   # smileid: clear | attention | block | error
    provider_reason: Mapped[str | None] = mapped_column(Text)
    provider_result: Mapped[dict | None] = mapped_column(JSONB)       # the verdict, without images or links
    consent_version: Mapped[str] = mapped_column(String(20))
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[OptionalTimestamp]
    decided_at: Mapped[OptionalTimestamp]
    decided_by: Mapped[str | None] = mapped_column(String(80))       # admin id | "smileid" | "system"
    decision_reason: Mapped[str | None] = mapped_column(Text)
    retain_until: Mapped[OptionalTimestamp]                           # set when the relationship ends
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    legal_hold_reason: Mapped[str | None] = mapped_column(Text)
    purged_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("method IN ('manual','smileid')", name="ck_kyc_submissions_method"),
        CheckConstraint("status IN ('started','pending','review','approved','rejected','superseded','expired')",
                        name="ck_kyc_submissions_status"),
        Index("ix_kyc_submissions_user", "user_id", "created_at"),
        Index("ix_kyc_submissions_retention", "retain_until", postgresql_where=text("purged_at IS NULL")),
    )


class KycDocument(Base):
    __tablename__ = "kyc_documents"

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"),
                                               index=True)
    submission_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("kyc_submissions.id", ondelete="RESTRICT"), index=True)
    kind: Mapped[str | None] = mapped_column(String(20))  # set when attached to a submission
    source: Mapped[str] = mapped_column(String(10))       # customer | smileid
    storage_ref: Mapped[str | None] = mapped_column(Text, index=True)    # NULL once destroyed
    sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[CreatedAt]
    purged_at: Mapped[OptionalTimestamp]

    __table_args__ = (
        CheckConstraint("source IN ('customer','smileid')", name="ck_kyc_documents_source"),
        CheckConstraint("kind IS NULL OR kind IN ('document_front','document_back','selfie','liveness',"
                        "'provider_document','provider_selfie','provider_id_photo')", name="ck_kyc_documents_kind"),
        CheckConstraint("(purged_at IS NULL) = (storage_ref IS NOT NULL)", name="ck_kyc_documents_purge"),
    )


class KycAccessLog(Base):
    __tablename__ = "kyc_access_log"

    id: Mapped[UUIDPk]
    admin_id: Mapped[str] = mapped_column(String(80))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    submission_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(30))  # view_document | legal_hold_on | legal_hold_off
    reason: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
