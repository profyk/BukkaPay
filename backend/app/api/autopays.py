"""Autopays (scheduled payments): set up with the PIN, then paid automatically on each due date.

    GET    /api/autopays                     mine, with the next due date
    POST   /api/autopays                     create (PIN = consent; no payee = reminder only)
    GET    /api/autopays/{id}                detail + recent runs
    PATCH  /api/autopays/{id}                change amount / wallet / end / reminders (PIN)
    POST   /api/autopays/{id}/pause|resume|skip|cancel
"""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.autopays import service as autopays
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.loyalty import AutoPay
from app.models.user import User
from app.services import pin_service

router = APIRouter(prefix="/api/autopays", tags=["autopays"])


@router.get("")
async def list_autopays(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(AutoPay).where(AutoPay.user_id == user.id)
                             .order_by(AutoPay.status, AutoPay.next_payment_date))).scalars()
    return [autopays.as_dict(a) for a in rows]


@router.post("", status_code=201, dependencies=[Depends(rate_limit("autopay", 20, 3600))])
async def create_autopay(body: dict, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    if body.get("payee"):
        await pin_service.verify_pin(db, user.id, body.get("pin"))  # consent to the future payments
    return autopays.as_dict(await autopays.create(db, user, body), [])


@router.get("/{autopay_id}")
async def get_autopay(autopay_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    a = await autopays.get_own(db, user.id, autopay_id)
    return autopays.as_dict(a, await autopays.runs(db, a))


@router.patch("/{autopay_id}")
async def edit_autopay(autopay_id: str, body: dict, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict:
    a = await autopays.get_own(db, user.id, autopay_id, lock=True)
    if a.payee_type != "reminder":
        await pin_service.verify_pin(db, user.id, body.get("pin"))
    a = await autopays.edit(db, a, user, body)
    return autopays.as_dict(a, await autopays.runs(db, a))


async def _act(fn, autopay_id: str, user: User, db: AsyncSession) -> dict:
    a = await fn(db, await autopays.get_own(db, user.id, autopay_id, lock=True))
    return autopays.as_dict(a, await autopays.runs(db, a))


@router.post("/{autopay_id}/pause")
async def pause(autopay_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(autopays.pause, autopay_id, user, db)


@router.post("/{autopay_id}/resume")
async def resume(autopay_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(autopays.resume, autopay_id, user, db)


@router.post("/{autopay_id}/skip")
async def skip(autopay_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(autopays.skip_next, autopay_id, user, db)


@router.post("/{autopay_id}/cancel")
async def cancel(autopay_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await _act(autopays.cancel, autopay_id, user, db)
