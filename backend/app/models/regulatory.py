"""Regulatory registers: FICA reporting (aml_alerts) and POPIA accountability (DSARs, incidents, cross-border
partners), plus the register of compliance exports and the goAML reporting settings. Services: app.compliance."""
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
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


class AmlAlert(Base):
    """aml_alerts_register: every transaction or activity flagged for a possible FIC report (FICA s28 CTR,
    s29 STR/SAR, s28A TPR), and what the compliance officer decided. Never deleted: a dismissed alert keeps
    its reason (FICA record keeping). Visible only to compliance roles (tipping-off, FICA s29(3))."""
    __tablename__ = "aml_alerts"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)        # our entity_reference in goAML
    report_type: Mapped[str | None] = mapped_column(String(4))             # CTR | STR | SAR | TPR (None: undecided)
    source: Mapped[str] = mapped_column(String(20))                         # rule | manual | screening
    rule: Mapped[str | None] = mapped_column(String(60))
    risk_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("risk_events.id"))
    case_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("compliance_cases.id"))
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"))
    # [{kind, id, reference, occurred_at, amount, currency, direction, method, counterparty}]
    transactions: Mapped[list] = mapped_column(JSONB, default=list)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(String(3))
    aware_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))    # when the institution became aware
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(14), default="open")
    indicators: Mapped[list] = mapped_column(JSONB, default=list)          # FIC indicator codes
    reason: Mapped[str | None] = mapped_column(Text)                       # goAML "reason" (grounds)
    action: Mapped[str | None] = mapped_column(Text)                       # goAML "action" (action taken)
    assigned_to: Mapped[str | None] = mapped_column(String(80))
    decided_by: Mapped[str | None] = mapped_column(String(80))
    decided_at: Mapped[OptionalTimestamp]
    dismissal_reason: Mapped[str | None] = mapped_column(Text)
    xml_sha256: Mapped[str | None] = mapped_column(String(64))             # the last goAML file generated
    xml_generated_at: Mapped[OptionalTimestamp]
    fic_reference: Mapped[str | None] = mapped_column(String(80))          # the FIC's report id once filed
    filed_at: Mapped[OptionalTimestamp]
    filed_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("report_type IS NULL OR report_type IN ('CTR','STR','SAR','TPR')", name="ck_aml_alerts_type"),
        CheckConstraint("status IN ('open','reviewing','ready','filed','dismissed')", name="ck_aml_alerts_status"),
        CheckConstraint("status <> 'dismissed' OR dismissal_reason IS NOT NULL", name="ck_aml_alerts_dismissal"),
        CheckConstraint("status <> 'filed' OR (fic_reference IS NOT NULL AND report_type IS NOT NULL)",
                        name="ck_aml_alerts_filed"),
        Index("ix_aml_alerts_status_due", "status", "due_at"),
    )


class GoamlSettings(Base):
    """The FIC goAML particulars of the reporting entity (one row, key 'default'): registration id, reporting
    person, code mappings from the FIC's lookups, and the FIC XSD the reports are validated against."""
    __tablename__ = "goaml_settings"

    key: Mapped[str] = mapped_column(String(20), primary_key=True)
    values: Mapped[dict] = mapped_column(JSONB, default=dict)
    xsd: Mapped[str | None] = mapped_column(Text)
    xsd_name: Mapped[str | None] = mapped_column(String(200))
    updated_by: Mapped[str | None] = mapped_column(String(80))
    updated_at: Mapped[OptionalTimestamp]


class DsarRequest(Base):
    """POPIA s23–s25 requests from data subjects (access, correction, deletion, objection), answered within 30 days."""
    __tablename__ = "dsar_requests"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), index=True)
    requester_name: Mapped[str] = mapped_column(Text)
    requester_contact: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12))   # access | correction | deletion | objection | other
    channel: Mapped[str] = mapped_column(String(20))  # email | app | letter | phone
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    identity_verified_at: Mapped[OptionalTimestamp]
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12), default="received")
    outcome: Mapped[str | None] = mapped_column(Text)
    refusal_ground: Mapped[str | None] = mapped_column(Text)  # e.g. FICA record keeping overrides deletion
    responded_at: Mapped[OptionalTimestamp]
    handled_by: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("kind IN ('access','correction','deletion','objection','other')", name="ck_dsar_kind"),
        CheckConstraint("status IN ('received','verifying','in_progress','completed','refused','withdrawn')",
                        name="ck_dsar_status"),
    )


class PrivacyIncident(Base):
    """POPIA s22 security compromises: notify the Information Regulator and affected people as soon as reasonably
    possible after discovery."""
    __tablename__ = "privacy_incidents"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    occurred_at: Mapped[OptionalTimestamp]
    severity: Mapped[str] = mapped_column(String(8))       # low | medium | high | critical
    data_categories: Mapped[list] = mapped_column(JSONB, default=list)
    affected_count: Mapped[int | None] = mapped_column(Integer)
    contained_at: Mapped[OptionalTimestamp]
    regulator_notified_at: Mapped[OptionalTimestamp]
    regulator_reference: Mapped[str | None] = mapped_column(String(80))
    subjects_notified_at: Mapped[OptionalTimestamp]
    not_notified_reason: Mapped[str | None] = mapped_column(Text)   # e.g. no reasonable belief of access
    root_cause: Mapped[str | None] = mapped_column(Text)
    remediation: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="open")
    reported_by: Mapped[str | None] = mapped_column(String(80))
    closed_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("severity IN ('low','medium','high','critical')", name="ck_privacy_incidents_severity"),
        CheckConstraint("status IN ('open','contained','notified','closed')", name="ck_privacy_incidents_status"),
    )


class CrossBorderPartner(Base):
    """POPIA s72: every operator or third party that receives personal information outside South Africa, what it
    receives, where, why, and on which s72(1) ground."""
    __tablename__ = "cross_border_partners"

    id: Mapped[UUIDPk]
    name: Mapped[str] = mapped_column(Text, unique=True)
    role: Mapped[str] = mapped_column(String(12))          # operator | third_party | joint
    countries: Mapped[list] = mapped_column(JSONB, default=list)   # where data is stored / processed (ISO-2)
    data_categories: Mapped[list] = mapped_column(JSONB, default=list)
    purpose: Mapped[str] = mapped_column(Text)
    s72_ground: Mapped[str] = mapped_column(String(24))
    agreement_reference: Mapped[str | None] = mapped_column(Text)
    agreement_signed_on: Mapped[date | None] = mapped_column(Date)
    last_reviewed_on: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(14), default="pending_review")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("role IN ('operator','third_party','joint')", name="ck_cbp_role"),
        # s72(1)(a) adequate law / binding rules / agreement; (b) consent; (c)/(d) contract; (e) benefit of subject
        CheckConstraint("s72_ground IN ('adequate_law','binding_agreement','consent','contract_with_subject',"
                        "'contract_in_interest','benefit_of_subject','to_be_confirmed')", name="ck_cbp_ground"),
        CheckConstraint("status IN ('pending_review','active','ended')", name="ck_cbp_status"),
    )


class ComplianceExport(Base):
    """Every regulatory export: who generated it, for which period, the SHA-256 of each file and of the whole set,
    and the compliance officer's sign-off (append-only, app.db.kyc_guard pattern)."""
    __tablename__ = "compliance_exports"

    id: Mapped[UUIDPk]
    kind: Mapped[str] = mapped_column(String(24))          # fica_pack | popia_register | goaml_xml
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    files: Mapped[dict] = mapped_column(JSONB, default=dict)   # filename → sha256
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    totals: Mapped[dict] = mapped_column(JSONB, default=dict)
    generated_by: Mapped[str] = mapped_column(String(80))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"),
                                                   default=lambda: datetime.now(UTC))
    signed_off_by: Mapped[str | None] = mapped_column(String(80))
    signed_off_name: Mapped[str | None] = mapped_column(Text)
    signed_off_at: Mapped[OptionalTimestamp]

    __table_args__ = (
        CheckConstraint("kind IN ('fica_pack','popia_register','goaml_xml','audit_bundle','rmcp','popia_paia_pack')",
                        name="ck_compliance_exports_kind"),
    )
