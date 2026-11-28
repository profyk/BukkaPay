"""Admin: edit the public website's content. Saves are
validated, versioned (optimistic locking), audited by `require`, and push a
refresh to the website."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.db.deps import get_db
from app.schemas.base import CamelModel
from app.website import content
from app.website import service as website_service

router = APIRouter(tags=["admin-website"])


class SectionIn(CamelModel):
    data: dict
    version: int | None = None


@router.get("/website")
async def get_website(_=Depends(require("website.view")), db: AsyncSession = Depends(get_db)):
    site = await website_service.get_site(db)
    return {"sections": list(content.SECTIONS), "site": site, "defaults": content.defaults()}


@router.put("/website/{key}")
async def save_section(key: str, body: SectionIn, ctx: AdminContext = Depends(require("website.manage")),
                       db: AsyncSession = Depends(get_db)):
    actor = ctx.admin.email if ctx.admin else "master-key"
    return await website_service.save(db, key, body.data, actor=actor, expected_version=body.version)

