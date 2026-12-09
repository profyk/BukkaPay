import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import AutoPayFrequency
from app.models.mixins import (
    CreatedOnlyMixin,
    Money,
    OptionalTimestamp,
    TimestampMixin,
    UUIDFk,
    UUIDPk,
)


class LoyaltyReward(Base, CreatedOnlyMixin):
    __tablename__ = "loyalty_rewards"

    id: Mapped[UUIDPk]
    user_id: Mapped[UUIDFk] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    points_earned: Mapped[int] = mapped_column(Integer)
    points_redeemed: Mapped[int] = mapped_column(Integer, default=0)
    tier: Mapped[str] = mapped_column(Text, default="bronze")
    total_points: Mapped[int] = mapped_column(Integer, default=0)


class AutoPay(Base, TimestampMixin):
    __tablename__ = "auto_pays"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_auto_pays_amount_positive"),
        CheckConstraint(
            "payee_type IN ('wallet','merchant','reminder') AND status IN ('active','paused','cancelled','ended') "
            "AND (payee_type <> 'wallet' OR payee_user_id IS NOT NULL) "
            "AND (payee_type <> 'merchant' OR payee_merchant_id IS NOT NULL) "
            "AND (payee_type = 'reminder' OR (source_card_id IS NOT NULL AND consent_at IS NOT NULL)) "
            "AND remind_days_before BETWEEN 0 AND 14", name="ck_auto_pays_engine"),
    )

    id: Mapped[UUIDPk]
    user_id: Mapped[UUIDFk] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    bill_name: Mapped[str] = mapped_column(Text)
    amount: Mapped[Money]
    frequency: Mapped[AutoPayFrequency] = mapped_column(
        Enum(AutoPayFrequency, name="autopay_frequency", native_enum=True, values_callable=lambda x: [e.value for e in x])
    )
    next_payment_date: Mapped[OptionalTimestamp]
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Scheduled-payments engine (0082). payee_type: wallet (a BukkaPay customer), merchant (a BukkaPay business) or
    # reminder (a bill paid outside BukkaPay: we only remind). Money moves only for wallet/merchant, from source_card_id,
    # with the PIN consent recorded at setup. Due dates follow start_date + n periods (31 Jan → 28 Feb → 31 Mar).
    payee_type: Mapped[str] = mapped_column(String(10), default="reminder", server_default="reminder")
    payee_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"))
    payee_merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="RESTRICT"))
    payee_label: Mapped[str | None] = mapped_column(Text)
    source_card_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallet_cards.id", ondelete="RESTRICT"))
    currency: Mapped[str | None] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(10), default="active", server_default="active", index=True)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    max_payments: Mapped[int | None] = mapped_column(Integer)
    payments_made: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    periods_elapsed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # incl. skipped
    remind_days_before: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_reminded_for: Mapped[date | None] = mapped_column(Date)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_reason: Mapped[str | None] = mapped_column(Text)


class AutoPayRun(Base, CreatedOnlyMixin):
    """One due date of an autopay: paid at most once (unique per due date), retried on insufficient funds."""

    __tablename__ = "auto_pay_runs"
    __table_args__ = (
        UniqueConstraint("autopay_id", "due_date", name="uq_auto_pay_runs_due"),
        CheckConstraint("status IN ('pending','paid','retrying','failed','skipped','reminded')",
                        name="ck_auto_pay_runs_status"),
    )

    id: Mapped[UUIDPk]
    autopay_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auto_pays.id", ondelete="CASCADE"), index=True)
    due_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    amount: Mapped[Money]
    reference: Mapped[str | None] = mapped_column(Text)  # transaction / merchant transaction id once paid
    error: Mapped[str | None] = mapped_column(Text)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Beneficiary(Base, CreatedOnlyMixin):
    __tablename__ = "beneficiaries"

    id: Mapped[UUIDPk]
    user_id: Mapped[UUIDFk] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(Text)
    wallet_id: Mapped[str] = mapped_column(Text)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
