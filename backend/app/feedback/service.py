"""Feedback from customers and merchants, and when to ask for a rating.

Asking well matters more than asking often:
  * only after something went right (a payment succeeded, a payout arrived) — the app passes `trigger`
  * accounts at least 7 days old, never more than once in 30 days, not within 90 days of an answer, and never again
    after 3 "not now"s
  * 4–5 stars → we suggest the App Store / Play Store review (happy people help others find us);
    1–3 stars → we ask what went wrong and route it to the team (no store prompt), and support can reply in-app
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.feedback import KINDS, STATUSES, Feedback, FeedbackPromptState
from app.models.user import User

GOOD_TRIGGERS = {"after_payment", "after_topup", "after_payout", "after_escrow_release", "after_autopay",
                 "after_withdrawal", "manual"}
MIN_ACCOUNT_AGE = timedelta(days=7)
PROMPT_GAP = timedelta(days=30)
ANSWER_GAP = timedelta(days=90)
MAX_DISMISSALS = 3
SOURCES = ("customer_app", "merchant_web", "pos_portal", "pay_page")


async def _state(db: AsyncSession, user_id: uuid.UUID) -> FeedbackPromptState:
    st = await db.get(FeedbackPromptState, user_id, with_for_update=True)
    if st is None:
        st = FeedbackPromptState(user_id=user_id, dismissals=0)
        db.add(st)
        await db.flush()
    return st


async def should_prompt(db: AsyncSession, user: User, trigger: str | None) -> dict:
    now = datetime.now(UTC)
    if trigger not in GOOD_TRIGGERS:
        return {"prompt": False, "reason": "not_a_good_moment"}
    if user.created_at and now - user.created_at < MIN_ACCOUNT_AGE and trigger != "manual":
        return {"prompt": False, "reason": "too_new"}
    st = await db.get(FeedbackPromptState, user.id)
    if st is not None:
        if st.dismissals >= MAX_DISMISSALS:
            return {"prompt": False, "reason": "dismissed"}
        if st.last_answered_at and now - st.last_answered_at < ANSWER_GAP:
            return {"prompt": False, "reason": "recently_answered"}
        if st.last_prompted_at and now - st.last_prompted_at < PROMPT_GAP and trigger != "manual":
            return {"prompt": False, "reason": "recently_asked"}
    st = await _state(db, user.id)
    st.last_prompted_at = now
    await db.flush()
    return {"prompt": True, "askNps": True}


async def dismiss(db: AsyncSession, user: User) -> None:
    st = await _state(db, user.id)
    st.dismissals = (st.dismissals or 0) + 1
    await db.flush()


def _int(v, lo: int, hi: int, field: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise ApiError(f"{field} must be a number") from None
    if not lo <= n <= hi:
        raise ApiError(f"{field} must be between {lo} and {hi}")
    return n


async def submit(db: AsyncSession, user: User | None, body: dict, *, merchant_id: uuid.UUID | None = None) -> Feedback:
    kind = body.get("kind") or ("rating" if body.get("rating") not in (None, "") else
                                "nps" if body.get("nps") not in (None, "") else None)
    if kind not in KINDS:
        raise ApiError("kind is rating, nps, idea, bug, praise or complaint")
    source = body.get("source") or "customer_app"
    if source not in SOURCES:
        raise ApiError("Unknown source")
    rating = _int(body.get("rating"), 1, 5, "rating")
    nps = _int(body.get("nps"), 0, 10, "nps")
    message = (str(body.get("message") or "").strip()[:4000]) or None
    if kind == "rating" and rating is None:
        raise ApiError("Choose 1 to 5 stars")
    if kind == "nps" and nps is None:
        raise ApiError("Choose a score from 0 to 10")
    if kind in ("idea", "bug", "complaint", "praise") and not message:
        raise ApiError("Tell us a little more")
    raw_ctx = body.get("context")
    ctx: dict = raw_ctx if isinstance(raw_ctx, dict) else {}
    context = {str(k): str(v)[:120] for k, v in list(ctx.items())[:12]}
    fb = Feedback(user_id=user.id if user else None, merchant_id=merchant_id, source=source, kind=kind, rating=rating,
                  nps=nps, message=message, context=context, status="new", tags=[])
    db.add(fb)
    if user is not None and kind in ("rating", "nps"):
        st = await _state(db, user.id)
        st.last_answered_at = datetime.now(UTC)
    await db.flush()
    return fb


def store_review_suggested(fb: Feedback) -> bool:
    return (fb.rating or 0) >= 4 or (fb.nps or 0) >= 9


async def summary(db: AsyncSession, days: int = 30, source: str | None = None) -> dict:
    since = datetime.now(UTC) - timedelta(days=days)
    base = [Feedback.created_at >= since] + ([Feedback.source == source] if source else [])
    avg, n_ratings = (await db.execute(select(func.avg(Feedback.rating), func.count(Feedback.rating))
                                       .where(*base, Feedback.rating.is_not(None)))).one()
    scores: list[int] = [int(s) for (s,) in (await db.execute(select(Feedback.nps).where(*base, Feedback.nps.is_not(None))))
                         .all() if s is not None]
    promoters = sum(1 for s in scores if s >= 9)
    detractors = sum(1 for s in scores if s <= 6)
    by_kind = dict((await db.execute(select(Feedback.kind, func.count()).where(*base).group_by(Feedback.kind))).all())
    open_count = (await db.execute(select(func.count()).select_from(Feedback)
                                   .where(Feedback.status.in_(("new", "triaged")), *([Feedback.source == source]
                                                                                     if source else [])))).scalar_one()
    stars = dict((await db.execute(select(Feedback.rating, func.count()).where(*base, Feedback.rating.is_not(None))
                                   .group_by(Feedback.rating))).all())
    day = func.date(Feedback.created_at)
    daily = [{"day": d.isoformat(), "count": c, "avgRating": float(a) if a is not None else None}
             for d, c, a in (await db.execute(
                 select(day, func.count(), func.avg(Feedback.rating)).where(*base).group_by(day).order_by(day))).all()]
    return {
        "days": days, "ratings": n_ratings, "averageRating": round(float(avg), 2) if avg is not None else None,
        "stars": {str(k): v for k, v in stars.items()},
        "npsResponses": len(scores),
        "nps": round(100 * (promoters - detractors) / len(scores)) if scores else None,
        "promoters": promoters, "passives": len(scores) - promoters - detractors, "detractors": detractors,
        "byKind": by_kind, "open": open_count, "daily": daily,
    }


async def triage(db: AsyncSession, fb_id: str, body: dict, *, admin: str) -> Feedback:
    try:
        fb = await db.get(Feedback, uuid.UUID(fb_id), with_for_update=True)
    except ValueError:
        fb = None
    if fb is None:
        raise ApiError("Feedback not found", status_code=404)
    if "status" in body:
        if body["status"] not in STATUSES:
            raise ApiError("Unknown status")
        fb.status = body["status"]
    if "tags" in body:
        tags = body["tags"] if isinstance(body["tags"], list) else []
        fb.tags = sorted({str(t).strip().lower()[:30] for t in tags if str(t).strip()})[:10]
    if "adminNote" in body:
        fb.admin_note = (str(body["adminNote"] or "").strip()[:2000]) or None
    reply = (str(body.get("reply") or "").strip()[:2000]) or None
    if reply and fb.user_id:
        from app.models.enums import NotificationType
        from app.services.notification_service import create_notification

        fb.reply = reply
        await create_notification(db, fb.user_id, NotificationType.INFO, "BukkaPay replied to your feedback", reply,
                                  related_id=str(fb.id), related_type="feedback")
    fb.handled_by, fb.handled_at = admin, datetime.now(UTC)
    await db.flush()
    return fb


def as_dict(fb: Feedback, *, admin: bool = False) -> dict:
    out: dict[str, object] = {"id": str(fb.id), "source": fb.source, "kind": fb.kind, "rating": fb.rating, "nps": fb.nps,
           "message": fb.message, "status": fb.status, "reply": fb.reply,
           "createdAt": fb.created_at.isoformat() if fb.created_at else None}
    if admin:
        out.update({"userId": str(fb.user_id) if fb.user_id else None,
                    "merchantId": str(fb.merchant_id) if fb.merchant_id else None, "context": fb.context or {},
                    "tags": fb.tags or [], "adminNote": fb.admin_note, "handledBy": fb.handled_by,
                    "handledAt": fb.handled_at.isoformat() if fb.handled_at else None})
    return out
