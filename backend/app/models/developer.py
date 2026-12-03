"""Developer platform records: every merchant-API request, and every outgoing webhook delivery with its attempts
(app.developer). Kept for support and disputes; request logs are pruned after 90 days."""
import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, OptionalTimestamp, UUIDPk


class ApiRequestLog(Base):
    __tablename__ = "api_request_logs"
    __table_args__ = (Index("ix_api_request_logs_merchant_created", "merchant_id", "created_at"),)

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="CASCADE"))
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    key_prefix: Mapped[str | None] = mapped_column(String(16))
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(Text)
    status_code: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[int] = mapped_column(Integer)
    ip: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[CreatedAt]


class WebhookDelivery(Base):
    """One event for one endpoint. The outbox does the retries; each attempt is recorded here.
    `failed` after the last retry is the dead letter: replayable by the merchant or an admin."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (
        CheckConstraint("status IN ('pending','succeeded','failed')", name="ck_webhook_deliveries_status"),
        Index("ix_webhook_deliveries_merchant_created", "merchant_id", "created_at"),
    )

    id: Mapped[UUIDPk]
    merchant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="CASCADE"))
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchant_webhook_endpoints.id", ondelete="CASCADE"), index=True)
    event_id: Mapped[str] = mapped_column(String(40), index=True)
    event_type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(10), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(Text)
    last_attempt_at: Mapped[OptionalTimestamp]
    delivered_at: Mapped[OptionalTimestamp]
    replay_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    replayed_by: Mapped[str | None] = mapped_column(String(60))  # merchant:<user id> | admin:<admin id>
    created_at: Mapped[CreatedAt]
