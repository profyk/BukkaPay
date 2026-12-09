"""Feedback & ratings.

    GET  /api/feedback/prompt?trigger=after_payment   should the app ask for a rating now?
    POST /api/feedback/prompt/dismiss                 "not now"
    POST /api/feedback                                rating / nps / idea / bug / praise / complaint
    GET  /api/feedback/mine                           what I sent, and BukkaPay's replies
    POST /api/merchants/{id}/feedback                 the same, from the merchant dashboard (as that business)
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.feedback import service as feedback
from app.models.feedback import Feedback
from app.models.user import User

router = APIRouter(prefix="/api", tags=["feedback"])


@router.get("/feedback/prompt")
async def prompt(trigger: str | None = Query(default=None), user: User = Depends(get_current_user),
                 db: AsyncSession = Depends(get_db)) -> dict:
    return await feedback.should_prompt(db, user, trigger)


@router.post("/feedback/prompt/dismiss")
async def dismiss(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    await feedback.dismiss(db, user)
    return {"ok": True}


@router.post("/feedback", status_code=201, dependencies=[Depends(rate_limit("feedback", 20, 3600))])
async def submit(body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    fb = await feedback.submit(db, user, {**body, "source": body.get("source") or "customer_app"})
    return {**feedback.as_dict(fb), "storeReview": feedback.store_review_suggested(fb),
            "thanks": "Thank you — this goes straight to the BukkaPay team."}


@router.get("/feedback/mine")
async def mine(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(Feedback).where(Feedback.user_id == user.id)
                             .order_by(Feedback.created_at.desc()).limit(50))).scalars()
    return [feedback.as_dict(f) for f in rows]


@router.post("/merchants/{merchant_id}/feedback", status_code=201,
             dependencies=[Depends(rate_limit("feedback", 20, 3600))])
async def merchant_submit(merchant_id: str, body: dict, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict:
    from app.api.merchant_platform import merchant_access

    merchant, _ = await merchant_access(db, merchant_id, user.id, "view")
    fb = await feedback.submit(db, user, {**body, "source": body.get("source") or "merchant_web"},
                               merchant_id=merchant.id)
    return {**feedback.as_dict(fb), "thanks": "Thank you — this goes straight to the BukkaPay team."}
