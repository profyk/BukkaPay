"""Feature flags: what is switched on, for whom, where (app.features.service).

One row per feature. The server decides availability for each customer or
merchant from: status, KYC level, account type, residence country, wallet
currency and the client platform. Hiding a button is never the control —
every route of a flagged feature calls `require_feature` on the server.
"""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

FEATURE_STATUSES = ("live", "coming_soon", "maintenance", "disabled")


class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    __table_args__ = (
        CheckConstraint("status IN ('live','coming_soon','maintenance','disabled')", name="ck_feature_flags_status"),
        CheckConstraint("min_kyc_level BETWEEN 0 AND 3", name="ck_feature_flags_kyc"),
    )

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), default="general")
    # live = usable · coming_soon = shown, not usable · maintenance = temporarily unavailable · disabled = hidden
    status: Mapped[str] = mapped_column(String(12), default="disabled")
    min_kyc_level: Mapped[int] = mapped_column(Integer, default=0)
    account_types: Mapped[list] = mapped_column(JSONB, default=list)  # [] = any; else personal / business
    countries: Mapped[list] = mapped_column(JSONB, default=list)  # [] = any open country; else ISO-2 allow-list
    currencies: Mapped[list] = mapped_column(JSONB, default=list)  # [] = any; else the customer must hold one
    platforms: Mapped[list] = mapped_column(JSONB, default=list)  # [] = all; else web / ios / android
    message: Mapped[str | None] = mapped_column(Text)  # shown to customers when it isn't available
    # Why it is off, for admins (e.g. "Waiting for Rain to confirm recurring card-not-present").
    dependency_note: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
