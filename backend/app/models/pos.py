"""BukkaPay POS Connect — merchant-presented dynamic QR payments at third-party retail checkouts (app.pos).

A retailer's POS asks BukkaPay for a payment session (merchant API, API key with the pos:write scope), shows the
transaction-specific QR BukkaPay returns, the customer scans it in the BukkaPay app, reviews and authorises, and
BukkaPay confirms to the POS by signed webhook (and the status API). Only merchant-presented dynamic QR: there is
no customer-presented code anywhere in POS Connect.

Money moves only through the existing ledger (one journal entry per payment / refund); these tables hold the
checkout context: integration approval, stores, tills, sessions and refunds.
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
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
SESSION_STATUSES = ("created", "qr_generated", "pending_customer", "processing", "successful", "failed", "expired",
                    "cancelled", "refund_pending", "partially_refunded", "refunded")


class PosIntegration(Base):
    """One per merchant: approval, environment and limits for accepting BukkaPay at its checkouts."""
    __tablename__ = "pos_integrations"

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"), unique=True)
    status: Mapped[str] = mapped_column(String(18), default="pending_approval")
    adapter: Mapped[str] = mapped_column(String(20), default="rest")       # app.pos.adapters
    pos_vendor: Mapped[str | None] = mapped_column(Text)                   # what the merchant told us it runs
    allowed_currencies: Mapped[list] = mapped_column(JSONB, default=list)
    per_payment_limit: Mapped[Decimal | None] = mapped_column(MONEY)
    daily_limit: Mapped[Decimal | None] = mapped_column(MONEY)
    qr_ttl_seconds: Mapped[int] = mapped_column(Integer, default=180)
    applied_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_by: Mapped[str | None] = mapped_column(String(80))
    approved_at: Mapped[OptionalTimestamp]
    status_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        CheckConstraint("status IN ('pending_approval','active','suspended','rejected')", name="ck_pos_int_status"),
        CheckConstraint("qr_ttl_seconds BETWEEN 30 AND 900", name="ck_pos_int_ttl"),
    )


class PosStore(Base):
    __tablename__ = "pos_stores"

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))          # the retailer's own store id
    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(10), default="active")
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        UniqueConstraint("merchant_id", "code", name="uq_pos_stores_code"),
        CheckConstraint("status IN ('active','suspended','closed')", name="ck_pos_stores_status"),
    )


class PosTerminal(Base):
    __tablename__ = "pos_terminals"

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"), index=True)
    store_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pos_stores.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))          # till / lane id
    label: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), default="active")
    last_seen_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        UniqueConstraint("store_id", "code", name="uq_pos_terminals_code"),
        CheckConstraint("status IN ('active','suspended','retired')", name="ck_pos_terminals_status"),
    )


class PosPaymentSession(Base):
    """One checkout payment request. Amount, currency, merchant, store and till are fixed at creation; the QR only
    carries an opaque signed reference to this row."""
    __tablename__ = "pos_payment_sessions"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(40), unique=True)       # pos_… (public transaction id)
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"))
    store_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pos_stores.id"))
    terminal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pos_terminals.id"))
    mode: Mapped[str] = mapped_column(String(4))                          # live | test (from the API key)
    merchant_reference: Mapped[str] = mapped_column(String(80))
    idempotency_key: Mapped[str] = mapped_column(String(120))
    request_hash: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    description: Mapped[str | None] = mapped_column(Text)
    basket_reference: Mapped[str | None] = mapped_column(String(80))
    pos_timestamp: Mapped[OptionalTimestamp]
    status: Mapped[str] = mapped_column(String(18), default="qr_generated")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    opened_at: Mapped[OptionalTimestamp]
    payer_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    payer_card_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("wallet_cards.id"))
    debit_currency: Mapped[str | None] = mapped_column(String(3))
    debit_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(20, 10))
    customer_fee: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    merchant_fee: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    net_to_merchant: Mapped[Decimal | None] = mapped_column(MONEY)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    refunded_amount: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    paid_at: Mapped[OptionalTimestamp]
    cancelled_at: Mapped[OptionalTimestamp]
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        UniqueConstraint("merchant_id", "idempotency_key", name="uq_pos_sessions_idempotency"),
        CheckConstraint("status IN (" + ",".join(f"'{s}'" for s in SESSION_STATUSES) + ")", name="ck_pos_sessions_status"),
        CheckConstraint("mode IN ('live','test')", name="ck_pos_sessions_mode"),
        CheckConstraint("amount > 0", name="ck_pos_sessions_amount"),
        CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount", name="ck_pos_sessions_refunded"),
        Index("ix_pos_sessions_merchant", "merchant_id", "created_at"),
        Index("ix_pos_sessions_expiry", "status", "expires_at"),
        Index("ix_pos_sessions_payer", "payer_user_id", "created_at"),
    )


class PosRefund(Base):
    __tablename__ = "pos_refunds"

    id: Mapped[UUIDPk]
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pos_payment_sessions.id"), index=True)
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id"))
    idempotency_key: Mapped[str] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("journal_entries.id"))
    requested_by: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[CreatedAt]

    __table_args__ = (
        UniqueConstraint("merchant_id", "idempotency_key", name="uq_pos_refunds_idempotency"),
        CheckConstraint("status IN ('successful','failed')", name="ck_pos_refunds_status"),
        CheckConstraint("amount > 0", name="ck_pos_refunds_amount"),
    )
