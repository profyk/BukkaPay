"""Admin: feature flags (Admin → Features). Changing one asks for the danger code and a reason."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.db.deps import get_db
from app.features import service as features
from app.models.features import FeatureFlag
from app.schemas.base import CamelModel

router = APIRouter(tags=["admin-features"])


class FeatureUpdate(CamelModel):
    status: str | None = None
    min_kyc_level: int | None = None
    account_types: list[str] | None = None
    countries: list[str] | None = None
    currencies: list[str] | None = None
    platforms: list[str] | None = None
    message: str | None = None


@router.get("/feature-flags")
async def list_flags(_ctx: AdminContext = Depends(require("network.view")),
                     db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(FeatureFlag).order_by(FeatureFlag.category, FeatureFlag.key))).scalars().all()
    return [features.present(f) for f in rows]


@router.patch("/feature-flags/{key}")
async def update_flag(key: str, body: FeatureUpdate, ctx: AdminContext = Depends(require("network.manage")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    admin_id = getattr(getattr(ctx, "admin", None), "id", None)
    flag = await features.update(db, key, body.model_dump(exclude_unset=True), admin_id)
    return features.present(flag)


@router.get("/providers/capabilities")
async def provider_capabilities(_ctx: AdminContext = Depends(require("network.view")),
                                db: AsyncSession = Depends(get_db)) -> dict:
    """What each provider's adapter really implements, where its contract is live, and whether its
    credentials are present (names only). app.orchestration.registry."""
    from app.orchestration import registry

    return {"capabilities": list(registry.CAPABILITIES), "providers": await registry.matrix(db)}
