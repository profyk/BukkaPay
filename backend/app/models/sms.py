"""Text messages (BulkSMS): every message we send or receive, and every
delivery report about it (app.sms.service).

Bodies of one-time codes are never stored. Statuses move forward only:
accepted → sent → delivered | failed (a late or replayed report can't move a
message backwards).
"""
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk


class SmsMessage(Base):
    __tablename__ = "sms_messages"
    __table_args__ = (
        Index("ix_sms_messages_created_at", "created_at"),
        Index("ix_sms_messages_to_number", "to_number"),
    )

    id: Mapped[UUIDPk]
    direction: Mapped[str] = mapped_column(String(3), default="out")  # out | in (a reply to us)
    # No foreign key on purpose: the row is written in its own transaction while
    # the request that sends the text may still hold the user row locked.
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    to_number: Mapped[str] = mapped_column(Text)
    from_number: Mapped[str | None] = mapped_column(Text)
    # phone_verification | phone_changed | email_changed | admin_test | reply | general
    purpose: Mapped[str] = mapped_column(String(32), default="general")
    body: Mapped[str | None] = mapped_column(Text)  # None for one-time codes
    provider: Mapped[str] = mapped_column(String(16), default="bulksms")
    provider_message_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    # accepted | scheduled | sent | delivered | failed | not_sent | received
    status: Mapped[str] = mapped_column(String(16), default="accepted")
    status_detail: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    credits: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    created_at: Mapped[CreatedAt]
    status_updated_at: Mapped[OptionalTimestamp]
    delivered_at: Mapped[OptionalTimestamp]


class SmsEvent(Base):
    """A delivery report or reply pushed by BulkSMS (webhook), or a status we
    looked up ourselves — kept as received, for the admin's report log."""

    __tablename__ = "sms_events"

    id: Mapped[UUIDPk]
    sms_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sms_messages.id", ondelete="CASCADE"), index=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(16))  # webhook | lookup
    kind: Mapped[str] = mapped_column(String(16))  # status | received | unknown
    status: Mapped[str | None] = mapped_column(String(16))
    status_detail: Mapped[str | None] = mapped_column(Text)
    applied: Mapped[bool] = mapped_column(default=False)  # did it change the message?
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
