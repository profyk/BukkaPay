"""Cross-border payouts to bank accounts and mobile wallets (Onafriq today;
TCIB and Thunes later behind the same PayoutRail interface).

All amounts are integer MINOR units with an ISO 4217 code. The ledger
postings convert exactly (app.core.money.Minor)."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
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
from app.models.mixins import CreatedAt, OptionalTimestamp, TimestampMixin, UUIDPk


class PayoutRecipient(Base, TimestampMixin):
    """A saved beneficiary: a bank account or a mobile wallet in a country."""

    __tablename__ = "payout_recipients"
    __table_args__ = (
        CheckConstraint("method IN ('bank','mobile_wallet')", name="ck_payout_recipients_method"),
        Index("ix_payout_recipients_user", "user_id", "deleted_at"),
    )

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"))
    # Set for a merchant's beneficiary (user_id is then the staff member who added it).
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="RESTRICT"), index=True)
    nickname: Mapped[str | None] = mapped_column(String(60))
    country: Mapped[str] = mapped_column(String(2))
    currency: Mapped[str] = mapped_column(String(3))
    method: Mapped[str] = mapped_column(String(14))
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    # Bank: bank_code + account_number (+ branch_code where the country uses one).
    bank_code: Mapped[str | None] = mapped_column(String(20))
    bank_name: Mapped[str | None] = mapped_column(String(80))
    branch_code: Mapped[str | None] = mapped_column(String(20))
    account_number: Mapped[str | None] = mapped_column(String(34))
    # Mobile wallet: E.164 number + operator.
    msisdn: Mapped[str | None] = mapped_column(String(16))
    operator: Mapped[str | None] = mapped_column(String(40))
    # Extra corridor fields (e.g. relationship, recipient address, ID number).
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    deleted_at: Mapped[OptionalTimestamp]


class Payout(Base, TimestampMixin):
    """quoted → confirmed → submitted → (processing) → paid
                          ↘ failed → reversed       paid → returned → reversed
    quoted → expired | cancelled. See app.payouts.states."""

    __tablename__ = "payouts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('quoted','pending_approval','confirmed','under_review','submitted','processing','paid',"
            "'failed','returned','reversed','expired','cancelled','rejected')", name="ck_payouts_status"),
        CheckConstraint("send_amount > 0 AND receive_amount > 0 AND fee_amount >= 0 AND fx_spread_amount >= 0",
                        name="ck_payouts_amounts"),
        CheckConstraint("(source_wallet_id IS NOT NULL) <> (merchant_id IS NOT NULL)", name="ck_payouts_source"),
        Index("ix_payouts_user", "user_id", "created_at"),
        Index("ix_payouts_status", "status", "updated_at"),
        Index("uq_payouts_provider_ref", "rail", "provider_reference", unique=True,
              postgresql_where=text("provider_reference IS NOT NULL")),
    )

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(24), unique=True)
    # Sent to the rail on every create call, so a retry never pays twice.
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"))
    # A customer's payout comes from their wallet; a merchant's from its balance (merchant_id, no wallet).
    source_wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallet_cards.id", ondelete="RESTRICT"))
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="RESTRICT"), index=True)
    # Merchant maker-checker and BukkaPay review (app.payouts.merchant).
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_at: Mapped[OptionalTimestamp]
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[OptionalTimestamp]
    review_note: Mapped[str | None] = mapped_column(Text)
    recipient_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("payout_recipients.id", ondelete="RESTRICT"))
    rail: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="quoted")
    country: Mapped[str] = mapped_column(String(2))
    method: Mapped[str] = mapped_column(String(14))
    # Money, in minor units. The customer pays send_amount + fee_amount (send currency).
    send_currency: Mapped[str] = mapped_column(String(3))
    send_amount: Mapped[int] = mapped_column(BigInteger)
    fee_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    receive_currency: Mapped[str] = mapped_column(String(3))
    receive_amount: Mapped[int] = mapped_column(BigInteger)
    # Our locked FX: mid rate (receive per 1 send) and the spread we keep (receive currency).
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    fx_spread_amount: Mapped[int] = mapped_column(BigInteger, default=0)
    quote_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str | None] = mapped_column(String(120))
    # Sponsor-bank rail: the ISO 20022 payment file that carries this payout (app.banking).
    bank_file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("bank_payment_files.id"),
                                                           index=True)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    debit_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    settle_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    reverse_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    confirmed_at: Mapped[OptionalTimestamp]
    completed_at: Mapped[OptionalTimestamp]
    purpose: Mapped[str | None] = mapped_column(String(40))


class PayoutBatch(Base, TimestampMixin):
    """Bulk payouts: a business uploads many beneficiaries at once (payroll, suppliers). Every valid row becomes an
    ordinary merchant payout on the shared engine (app.payouts.batches), so all single-payout controls apply."""

    __tablename__ = "payout_batches"
    __table_args__ = (
        CheckConstraint("status IN ('draft','pending_approval','processing','completed','cancelled','rejected')",
                        name="ck_payout_batches_status"),
        CheckConstraint("item_count >= 0 AND valid_count >= 0 AND total_send >= 0 AND total_fee >= 0",
                        name="ck_payout_batches_totals"),
        Index("ix_payout_batches_merchant", "merchant_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="RESTRICT"))
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(80))
    source_currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    valid_count: Mapped[int] = mapped_column(Integer, default=0)
    total_send: Mapped[int] = mapped_column(BigInteger, default=0)   # minor units, valid rows
    total_fee: Mapped[int] = mapped_column(BigInteger, default=0)    # minor units, estimated at submission
    submitted_at: Mapped[OptionalTimestamp]
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_at: Mapped[OptionalTimestamp]
    completed_at: Mapped[OptionalTimestamp]
    rejection_reason: Mapped[str | None] = mapped_column(Text)


class PayoutBatchItem(Base):
    """One uploaded row: valid / invalid (with the reason) before submission; created (→ its payout) / failed
    (with the reason, no money moved for it) after."""

    __tablename__ = "payout_batch_items"
    __table_args__ = (
        CheckConstraint("status IN ('valid','invalid','created','failed','skipped')", name="ck_payout_batch_items_status"),
        CheckConstraint("amount >= 0", name="ck_payout_batch_items_amount"),
        Index("uq_payout_batch_items_line", "batch_id", "line_no", unique=True),
    )

    id: Mapped[UUIDPk]
    batch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("payout_batches.id", ondelete="CASCADE"))
    line_no: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSONB, default=dict)  # the cleaned row (account numbers kept for payment)
    amount: Mapped[int] = mapped_column(BigInteger, default=0)  # minor units of the batch's source currency
    status: Mapped[str] = mapped_column(String(10), default="valid")
    error: Mapped[str | None] = mapped_column(Text)
    recipient_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("payout_recipients.id"))
    payout_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("payouts.id"), unique=True)
    created_at: Mapped[CreatedAt]
