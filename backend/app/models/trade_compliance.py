"""Trade compliance: progressive KYC/KYB tiers, pre-approved corporate trade limits, SARB allowances, trade
payments with documents and step-up review, post-import customs tracking, and consent records.
Services: app.trade_compliance. Nothing here moves money: trade payments gate the existing flows (trade invoices /
escrow in app.trade.service, transfers abroad in app.payouts.service), whose journal entries are the ledger.
"""
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk

ZAR = Numeric(18, 2)


class KycKybRecord(Base):
    """kyc_kyb_records: one per customer (subject_type user) or business (merchant). Adds to — never copies — the
    identity fields on users / merchants and the identity records in app.models.kyc."""
    __tablename__ = "kyc_kyb_records"

    id: Mapped[UUIDPk]
    subject_type: Mapped[str] = mapped_column(String(8))          # user | merchant
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), unique=True)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"), unique=True)
    tier: Mapped[int] = mapped_column(Integer, default=0)          # 0 none · 1 basic · 2 full · 3 verified business
    id_verification_status: Mapped[str] = mapped_column(String(16), default="pending")
    liveness_status: Mapped[str] = mapped_column(String(12), default="not_done")
    residential_address_enc: Mapped[str | None] = mapped_column(Text)
    address_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    address_verified_at: Mapped[OptionalTimestamp]
    source_of_funds: Mapped[str | None] = mapped_column(Text)
    source_of_funds_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_of_funds_verified_at: Mapped[OptionalTimestamp]
    sars_tax_number: Mapped[str | None] = mapped_column(String(20))
    sars_customs_code: Mapped[str | None] = mapped_column(String(20))   # SARS importer / exporter code
    cipc_registration_number: Mapped[str | None] = mapped_column(String(30))
    cipc_verified_at: Mapped[OptionalTimestamp]
    bank_proof_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    tcs_pin_enc: Mapped[str | None] = mapped_column(Text)                # SARS Tax Compliance Status PIN
    tcs_pin_verified_at: Mapped[OptionalTimestamp]
    tcs_pin_expires_on: Mapped[date | None] = mapped_column(Date)
    pre_approved_trade_limit_zar: Mapped[Decimal | None] = mapped_column(ZAR)
    monthly_trade_limit_zar: Mapped[Decimal | None] = mapped_column(ZAR)
    limits_set_by: Mapped[str | None] = mapped_column(String(80))
    limits_set_at: Mapped[OptionalTimestamp]
    allowance_year: Mapped[int | None] = mapped_column(Integer)
    annual_sda_used_zar: Mapped[Decimal] = mapped_column(ZAR, default=Decimal("0"), server_default="0")
    annual_fia_used_zar: Mapped[Decimal] = mapped_column(ZAR, default=Decimal("0"), server_default="0")
    screening_status: Mapped[str] = mapped_column(String(16), default="not_screened")
    screened_at: Mapped[OptionalTimestamp]
    risk_rating: Mapped[str] = mapped_column(String(6), default="medium")
    risk_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[OptionalTimestamp]

    __table_args__ = (
        CheckConstraint("subject_type IN ('user','merchant')", name="ck_kkr_subject"),
        CheckConstraint("(subject_type = 'user') = (user_id IS NOT NULL AND merchant_id IS NULL) AND "
                        "(subject_type = 'merchant') = (merchant_id IS NOT NULL)", name="ck_kkr_subject_ids"),
        CheckConstraint("tier BETWEEN 0 AND 3", name="ck_kkr_tier"),
        CheckConstraint("risk_rating IN ('low','medium','high')", name="ck_kkr_risk"),
        CheckConstraint("screening_status IN ('not_screened','clear','potential_match','match')", name="ck_kkr_screening"),
        CheckConstraint("pre_approved_trade_limit_zar IS NULL OR pre_approved_trade_limit_zar >= 0", name="ck_kkr_limit"),
        CheckConstraint("monthly_trade_limit_zar IS NULL OR monthly_trade_limit_zar >= 0", name="ck_kkr_monthly"),
    )


class BeneficialOwner(Base):
    """beneficial_owners of a Tier 3 business (natural persons who ultimately own or control it)."""
    __tablename__ = "beneficial_owners"

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"), index=True)
    full_name: Mapped[str] = mapped_column(Text)
    id_type: Mapped[str] = mapped_column(String(12))               # national_id | passport
    id_number_enc: Mapped[str] = mapped_column(Text)
    nationality: Mapped[str | None] = mapped_column(String(2))
    ownership_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    control_type: Mapped[str] = mapped_column(String(12), default="shareholding")  # shareholding | voting | control
    is_director: Mapped[bool] = mapped_column(Boolean, default=False)
    is_pep: Mapped[bool] = mapped_column(Boolean, default=False)
    screening_status: Mapped[str] = mapped_column(String(16), default="not_screened")
    id_document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[OptionalTimestamp]
    removed_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("ownership_percent >= 0 AND ownership_percent <= 100", name="ck_bo_percent"),
        CheckConstraint("screening_status IN ('not_screened','clear','potential_match','match')", name="ck_bo_screening"),
    )


DOC_KINDS = ("commercial_invoice", "proforma_invoice", "bill_of_lading", "airway_bill", "sars_sad500",
             "source_of_funds", "tcs_pin", "cipc_registration", "tax_registration", "customs_code", "bank_proof",
             "director_id", "proof_of_address", "other")


class TradeDocument(Base):
    """trade_documents: invoices, transport documents, customs declarations, source of funds, SARS / CIPC evidence.
    A customs document can be "awaited" (no file yet) with a due date: the post-import tracker."""
    __tablename__ = "trade_documents"

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"))
    trade_payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("trade_payments.id"),
                                                              index=True)
    kind: Mapped[str | None] = mapped_column(String(20))
    storage_ref: Mapped[str | None] = mapped_column(Text, index=True)
    sha256: Mapped[str | None] = mapped_column(String(64))
    mime_type: Mapped[str | None] = mapped_column(String(40))
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    reference: Mapped[str | None] = mapped_column(String(80))     # invoice / B/L / AWB / SAD500 number
    status: Mapped[str] = mapped_column(String(10), default="uploaded")
    due_at: Mapped[OptionalTimestamp]
    received_at: Mapped[OptionalTimestamp]
    reminders_sent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    verified_by: Mapped[str | None] = mapped_column(String(80))
    verified_at: Mapped[OptionalTimestamp]
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("status IN ('uploaded','awaiting','received','verified','rejected','overdue')",
                        name="ck_trade_documents_status"),
        CheckConstraint("kind IS NULL OR kind IN (" + ",".join(f"'{k}'" for k in DOC_KINDS) + ")",
                        name="ck_trade_documents_kind"),
        CheckConstraint("status IN ('awaiting','overdue','received') OR storage_ref IS NOT NULL", name="ck_trade_documents_file"),
        Index("ix_trade_documents_due", "status", "due_at"),
    )


class BopCode(Base):
    """SARB Balance of Payments reporting categories offered for trade payments. Maintained by the compliance team
    from the Authorised Dealer's BoP reporting manual; a code can be used only once marked verified."""
    __tablename__ = "bop_codes"

    code: Mapped[str] = mapped_column(String(10), primary_key=True)
    description: Mapped[str] = mapped_column(Text)
    direction: Mapped[str] = mapped_column(String(8))              # outward | inward
    advance_import: Mapped[bool] = mapped_column(Boolean, default=False)  # starts the customs-document tracker
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_by: Mapped[str | None] = mapped_column(String(80))
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (CheckConstraint("direction IN ('outward','inward')", name="ck_bop_direction"),)


class TradePayment(Base):
    """A domestic or cross-border trade payment going through the compliance gate before the existing payment flow
    runs (trade invoice instant / escrow, or a transfer-abroad quote)."""
    __tablename__ = "trade_payments"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    payer_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    payer_merchant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"))
    kind: Mapped[str] = mapped_column(String(14))                  # domestic | cross_border
    settlement: Mapped[str] = mapped_column(String(8))             # instant | escrow
    trade_invoice_reference: Mapped[str | None] = mapped_column(String(24))
    payout_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("payouts.id"))
    escrow_contract_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("escrow_contracts.id"))
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    from_card_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("wallet_cards.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(3))
    amount_zar: Mapped[Decimal] = mapped_column(ZAR)
    corridor: Mapped[str | None] = mapped_column(String(16))      # e.g. ZA-NG
    bop_code: Mapped[str | None] = mapped_column(String(10), ForeignKey("bop_codes.code"))
    invoice_ref: Mapped[str | None] = mapped_column(String(80))
    purpose: Mapped[str | None] = mapped_column(Text)
    originator_details: Mapped[dict] = mapped_column(JSONB, default=dict)
    beneficiary_details: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="pending_documents")
    route: Mapped[str | None] = mapped_column(String(12))          # auto | edd
    route_reasons: Mapped[list] = mapped_column(JSONB, default=list)
    required_documents: Mapped[list] = mapped_column(JSONB, default=list)
    aml_flag_status: Mapped[str] = mapped_column(String(12), default="clear")
    allowance: Mapped[str | None] = mapped_column(String(6))       # sda | fia (individuals abroad)
    reviewed_by: Mapped[str | None] = mapped_column(String(80))
    reviewed_at: Mapped[OptionalTimestamp]
    review_note: Mapped[str | None] = mapped_column(Text)
    customs_due_at: Mapped[OptionalTimestamp]
    customs_status: Mapped[str | None] = mapped_column(String(12))  # awaiting | received | overdue | not_required
    failure_reason: Mapped[str | None] = mapped_column(Text)
    executed_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("kind IN ('domestic','cross_border')", name="ck_tp_kind"),
        CheckConstraint("settlement IN ('instant','escrow')", name="ck_tp_settlement"),
        CheckConstraint("status IN ('pending_documents','pending_edd_review','approved','held_in_escrow',"
                        "'released_on_milestone','completed','rejected','failed','cancelled')", name="ck_tp_status"),
        CheckConstraint("aml_flag_status IN ('clear','flagged','escalated')", name="ck_tp_aml"),
        CheckConstraint("kind = 'domestic' OR bop_code IS NOT NULL OR status IN ('pending_documents','cancelled')",
                        name="ck_tp_bop"),
        CheckConstraint("amount > 0 AND amount_zar >= 0", name="ck_tp_amount"),
        Index("ix_trade_payments_status", "status", "created_at"),
    )


class TradePaymentEvent(Base):
    """Every routing decision, document, review and execution step of a trade payment (append-only)."""
    __tablename__ = "trade_payment_events"

    id: Mapped[UUIDPk]
    trade_payment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("trade_payments.id"), index=True)
    event: Mapped[str] = mapped_column(String(30))
    actor: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))


class ConsentRecord(Base):
    """POPIA consents with the notice version shown: privacy policy, terms, s72 cross-border transfer, marketing."""
    __tablename__ = "consent_records"

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    version: Mapped[str] = mapped_column(String(40))
    channel: Mapped[str] = mapped_column(String(12), default="app")
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("kind IN ('privacy_policy','terms','s72_cross_border','marketing')", name="ck_consent_kind"),
    )
