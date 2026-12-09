"""Admin → Feedback: ratings, NPS and messages from customers and merchants; triage, tag and reply."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.db.deps import get_db
from app.feedback import service as feedback
from app.models.feedback import Feedback

router = APIRouter(tags=["admin-feedback"])


@router.get("/feedback")
async def list_feedback(status: str | None = None, kind: str | None = None, source: str | None = None,
                        days: int = Query(default=30, ge=1, le=365), _=Depends(require("support.view")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    stmt = select(Feedback)
    for col, v in ((Feedback.status, status), (Feedback.kind, kind), (Feedback.source, source)):
        if v:
            stmt = stmt.where(col == v)
    rows = (await db.execute(stmt.order_by(Feedback.created_at.desc()).limit(300))).scalars()
    return {"summary": await feedback.summary(db, days, source), "items": [feedback.as_dict(f, admin=True) for f in rows]}


@router.patch("/feedback/{feedback_id}")
async def triage(feedback_id: str, body: dict, ctx: AdminContext = Depends(require("support.manage")),
                 db: AsyncSession = Depends(get_db)) -> dict:
    who = ctx.admin.email if ctx.admin else "master_key"
    return feedback.as_dict(await feedback.triage(db, feedback_id, body, admin=who), admin=True)
