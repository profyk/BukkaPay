"""Contact change requests: the only way an account's email address or mobile
number changes (app.services.contact_change). Kept forever as the audit trail.

A request is complete only when BOTH one-time codes come back — one sent to
the current contact (proves the customer owns the account's contact now) and
one sent to the new contact (proves they own it) — together with the
customer's password or transaction PIN. Admins can open a request on the
customer's behalf, resend or cancel it; they never see a code and can never
complete or force a change.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk


class ContactChangeRequest(Base):
    __tablename__ = "contact_change_requests"
    __table_args__ = (
        CheckConstraint("kind IN ('email','phone')", name="ck_contact_change_kind"),
        CheckConstraint("status IN ('pending','completed','cancelled','expired','failed')",
                        name="ck_contact_change_status"),
        CheckConstraint("old_channel IN ('email','phone')", name="ck_contact_change_old_channel"),
        Index("ix_contact_change_requests_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8))  # email | phone
    old_value: Mapped[str | None] = mapped_column(Text)  # what the account had (None: no number yet)
    new_value: Mapped[str] = mapped_column(Text)
    # Where the "it's really you" code went: the old contact itself, or — when the old
    # one was never confirmed (or there is none) — the account's other contact.
    old_channel: Mapped[str] = mapped_column(String(8))
    old_destination: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="pending")
    # Phone codes are ours (hashed); email codes are Supabase's (never seen by us).
    old_code_hash: Mapped[str | None] = mapped_column(String(64))
    new_code_hash: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    initiated_by: Mapped[str] = mapped_column(String(8), default="customer")  # customer | admin
    admin_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # facilitating admin, if any
    admin_note: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    codes_sent_at: Mapped[OptionalTimestamp]
    completed_at: Mapped[OptionalTimestamp]
    cancelled_at: Mapped[OptionalTimestamp]
    cancelled_by: Mapped[str | None] = mapped_column(String(16))  # customer | admin | system
