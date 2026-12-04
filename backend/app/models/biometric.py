"""Biometric sign-in devices (app.services.biometric_service).

Turning on Face ID / fingerprint sign-in on a phone gives that phone a random secret. Only its SHA-256 is
stored here; the phone keeps the secret in its secure keychain, unlocked by the device's own biometrics.
No password is ever stored on the phone. Each sign-in rotates the secret (the previous one stays valid until
the new one is used once, so a lost response can't lock the phone out). Revoked by the customer, by a
password reset, or when the account is closed.
"""
import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk


class BiometricDevice(Base):
    __tablename__ = "biometric_devices"

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               index=True)
    name: Mapped[str] = mapped_column(Text)
    platform: Mapped[str] = mapped_column(String(10))  # ios | android
    secret_hash: Mapped[str] = mapped_column(String(64))
    previous_hash: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[CreatedAt]
    last_used_at: Mapped[OptionalTimestamp]
    revoked_at: Mapped[OptionalTimestamp]
    revoked_reason: Mapped[str | None] = mapped_column(String(40))
