"""Sponsor-bank rail: BukkaPay's own accounts at its bank(s), the ISO 20022 payment files sent to the bank, and the
status reports / statements received back (app.banking). Bank-agnostic: any bank that accepts pain.001 credit
transfers and returns pain.002 / camt.053 (Access Bank, Ecobank, Standard Bank, Absa, Nedbank, FNB…).

No secrets here: account numbers and bank codes of BukkaPay's own accounts are operational data, managed in admin.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk

MONEY = Numeric(18, 2)
ACCOUNT_PURPOSES = ("payouts", "safeguarding", "collections")
FILE_STATUSES = ("created", "accepted", "partially_accepted", "rejected", "completed")


class BankAccount(Base):
    """An account BukkaPay holds at a bank: the debtor of payout files, and/or a safeguarding (trust) account whose
    statements prove reserves. Linked to the bank's custodian row (Admin → Network → Custodians)."""
    __tablename__ = "bank_accounts"

    id: Mapped[UUIDPk]
    custodian_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("custodians.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(14))
    currency: Mapped[str] = mapped_column(String(3))
    account_name: Mapped[str] = mapped_column(Text)
    account_number: Mapped[str] = mapped_column(String(40))  # IBAN or the bank's own account number
    bank_bic: Mapped[str | None] = mapped_column(String(11))
    branch_code: Mapped[str | None] = mapped_column(String(20))  # national clearing code (e.g. ZA branch code)
    country_code: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(10), default="active")
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        UniqueConstraint("account_number", "currency", name="uq_bank_account_number"),
        CheckConstraint(f"purpose IN {ACCOUNT_PURPOSES}", name="ck_bank_account_purpose"),
        CheckConstraint("status IN ('active','inactive')", name="ck_bank_account_status"),
    )


class BankPaymentFile(Base):
    """One pain.001 credit-transfer file: the payouts it carries are linked by payouts.bank_file_id."""
    __tablename__ = "bank_payment_files"

    id: Mapped[UUIDPk]
    bank_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("bank_accounts.id"), index=True)
    message_id: Mapped[str] = mapped_column(String(35), unique=True)
    currency: Mapped[str] = mapped_column(String(3))
    payout_count: Mapped[int] = mapped_column(Integer)
    control_sum: Mapped[Decimal] = mapped_column(MONEY)
    status: Mapped[str] = mapped_column(String(20), default="created")
    xml: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(120))
    downloaded_at: Mapped[OptionalTimestamp]
    status_reported_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (CheckConstraint(f"status IN {FILE_STATUSES}", name="ck_bank_file_status"),)


class BankFileImport(Base):
    """A status report (pain.002) or statement (camt.053) received from a bank. The same file is never applied twice
    (sha256), and its outcome is kept for the audit trail."""
    __tablename__ = "bank_file_imports"

    id: Mapped[UUIDPk]
    kind: Mapped[str] = mapped_column(String(10))  # pain002 | camt053
    bank_account_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("bank_accounts.id"))
    message_id: Mapped[str | None] = mapped_column(String(35))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    imported_by: Mapped[str] = mapped_column(String(120))
    statement_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[CreatedAt]

    __table_args__ = (CheckConstraint("kind IN ('pain002','camt053')", name="ck_bank_import_kind"),)
