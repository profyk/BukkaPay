"""Customer feature availability and the Explore Features directory (app.features.service).
The client says which platform it runs on in `X-Client-Platform` (web / ios / android)."""
from fastapi import APIRouter, Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.errors import ApiError
from app.db.deps import get_db
from app.features import service as features
from app.models.user import User

router = APIRouter(prefix="/api/features", tags=["features"])


@router.get("/explore")
async def explore(
    user_id=Depends(get_current_user_id), x_client_platform: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    return {"sections": await features.explore(db, user, x_client_platform)}


@router.get("/{key}")
async def availability(
    key: str, user_id=Depends(get_current_user_id), x_client_platform: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    user = await db.get(User, user_id)
    a = await features.evaluate(db, user, key, x_client_platform)
    return {"key": a.key, "status": a.status, "available": a.available, "message": a.message}
