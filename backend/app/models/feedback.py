"""What customers and merchants tell us: app ratings, recommend scores (NPS), ideas, bugs and complaints."""
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import CreatedAt, UUIDPk

KINDS = ("rating", "nps", "idea", "bug", "praise", "complaint")
STATUSES = ("new", "triaged", "planned", "done", "wont_fix")


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("kind IN ('rating','nps','idea','bug','praise','complaint')", name="ck_feedback_kind"),
        CheckConstraint("status IN ('new','triaged','planned','done','wont_fix')", name="ck_feedback_status"),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="ck_feedback_rating"),
        CheckConstraint("nps IS NULL OR nps BETWEEN 0 AND 10", name="ck_feedback_nps"),
        CheckConstraint("source IN ('customer_app','merchant_web','pos_portal','pay_page')", name="ck_feedback_source"),
    )

    id: Mapped[UUIDPk]
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
                                                      index=True)
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="SET NULL"), index=True)
    source: Mapped[str] = mapped_column(String(14))
    kind: Mapped[str] = mapped_column(String(10), index=True)
    rating: Mapped[int | None] = mapped_column(Integer)
    nps: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str | None] = mapped_column(Text)
    context: Mapped[dict] = mapped_column(JSONB, default=dict)  # screen, trigger (after_payment…), platform, version
    status: Mapped[str] = mapped_column(String(10), default="new", index=True)
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    admin_note: Mapped[str | None] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)  # sent to the person as a notification
    handled_by: Mapped[str | None] = mapped_column(Text)
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[CreatedAt]


class FeedbackPromptState(Base):
    """When we last asked someone to rate us, so we ask rarely and at good moments."""

    __tablename__ = "feedback_prompt_state"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               primary_key=True)
    last_prompted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissals: Mapped[int] = mapped_column(Integer, default=0)
