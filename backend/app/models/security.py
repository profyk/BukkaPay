"""Security Centre data: what happened (security_events) and who is kept out (ip_blocks)."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, UUIDPk


class SecurityEvent(Base):
    """Append-only: failed sign-ins / codes / PINs, rate-limit hits, blocked visits, rejected webhooks, admin actions."""

    __tablename__ = "security_events"
    __table_args__ = (Index("ix_security_events_created_at", "created_at"),)

    id: Mapped[UUIDPk]
    created_at: Mapped[CreatedAt]
    kind: Mapped[str] = mapped_column(String(32), index=True)
    severity: Mapped[str] = mapped_column(String(8), default="low")  # low | medium | high
    ip: Mapped[str | None] = mapped_column(String(45), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    method: Mapped[str | None] = mapped_column(String(8))
    path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[int | None] = mapped_column(Integer)
    user_agent: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)


class IpBlock(Base):
    """An address or network kept out of the API (not provider webhooks). `auto` blocks expire; manual ones may."""

    __tablename__ = "ip_blocks"

    id: Mapped[UUIDPk]
    created_at: Mapped[CreatedAt]
    cidr: Mapped[str] = mapped_column(String(49), index=True)  # 1.2.3.4/32, 2001:db8::/48 …
    source: Mapped[str] = mapped_column(String(6))  # auto | manual
    reason: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(Text)
    lifted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifted_by: Mapped[str | None] = mapped_column(Text)
