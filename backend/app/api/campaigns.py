"""Contribution campaigns: customer routes (/api/campaigns) and admin reporting (/api/admin/contributions).
The public side is the payment link itself (GET /api/payment-links/{id} carries `campaign`)."""
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.api.deps import get_current_user_id
from app.contributions import campaigns
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.contribution import Contribution, ContributionGroup
from app.models.user import User
from app.schemas.base import CamelModel

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])
admin_router = APIRouter(tags=["admin-contributions"])


def share_url(group: ContributionGroup) -> str:
    return f"{get_settings().pay_web_url.rstrip('/')}/{group.payment_link_id}"


async def _owner_view(db: AsyncSession, group: ContributionGroup, *, with_list: bool = False) -> dict:
    out = {**await campaigns.public_view(db, group), "shareUrl": share_url(group), "linkId": str(group.payment_link_id),
           "showTotal": group.show_total, "raisedTotal": str((await campaigns.raised(db, group))[1])}
    if with_list:
        rows = (await db.execute(select(Contribution).where(Contribution.group_id == group.id)
                                 .order_by(Contribution.created_at.desc()).limit(500))).scalars().all()
        out["contributionsList"] = [{"name": c.contributor_name, "amount": str(c.amount), "fee": str(c.fee or 0),
                                     "net": str(c.net if c.net is not None else c.amount), "method": c.method,
                                     "at": c.created_at.isoformat()} for c in rows]
    return out


class CampaignIn(CamelModel):
    title: str
    description: str | None = None
    campaign_type: str
    currency: str
    end_date: datetime
    target: str | None = None
    beneficiary_note: str | None = None
    show_total: bool = True


@router.post("", status_code=201, dependencies=[Depends(rate_limit("campaign-create", 10, 3600))])
async def create(body: CampaignIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    g = await campaigns.create(db, user, title=body.title, description=body.description,
                               campaign_type=body.campaign_type, currency=body.currency, end_date=body.end_date,
                               target=body.target, beneficiary_note=body.beneficiary_note, show_total=body.show_total)
    return await _owner_view(db, g)


@router.get("")
async def mine(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(ContributionGroup).where(ContributionGroup.creator_id == user_id,
                                                             ContributionGroup.payment_link_id.is_not(None))
                             .order_by(ContributionGroup.created_at.desc()))).scalars().all()
    return [await _owner_view(db, g) for g in rows]


async def _own(db: AsyncSession, user_id, campaign_id: str) -> ContributionGroup:
    import uuid

    try:
        cid = uuid.UUID(campaign_id)
    except ValueError:
        raise ApiError("Campaign not found", status_code=404) from None
    g = await db.get(ContributionGroup, cid)
    if g is None or g.creator_id != user_id or g.payment_link_id is None:
        raise ApiError("Campaign not found", status_code=404)
    return g


@router.get("/types")
async def types(user_id=Depends(get_current_user_id)) -> list[dict]:
    return [{"value": k, "label": v} for k, v in campaigns.CAMPAIGN_TYPES.items()]


@router.get("/{campaign_id}")
async def detail(campaign_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    return await _owner_view(db, await _own(db, user_id, campaign_id), with_list=True)


@router.post("/{campaign_id}/close")
async def close(campaign_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    g = await _own(db, user_id, campaign_id)
    await campaigns.close(db, g, by="customer")
    return await _owner_view(db, g)


# ─── admin ──────────────────────────────────────────────────────────────────


@admin_router.get("/contributions")
async def admin_list(status: str | None = Query(default=None, max_length=12),
                     _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db)) -> dict:
    items = await campaigns.admin_list(db, status=status)
    totals: dict = {}
    for i in items:
        t = totals.setdefault(i["currency"], {"currency": i["currency"], "campaigns": 0, "collected": 0.0, "fees": 0.0})
        t["campaigns"] += 1
        t["collected"] += float(i["collected"])
        t["fees"] += float(i["fees"])
    for i in items:
        g = await db.get(ContributionGroup, __import__("uuid").UUID(i["id"]))
        i["shareUrl"] = share_url(g)
    return {"items": items, "totals": [{**t, "collected": f"{t['collected']:.2f}", "fees": f"{t['fees']:.2f}"}
                                       for t in totals.values()]}


@admin_router.get("/contributions/{campaign_id}")
async def admin_detail(campaign_id: str, _ctx: AdminContext = Depends(require("transactions.view")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    import uuid

    g = await db.get(ContributionGroup, uuid.UUID(campaign_id))
    if g is None or g.payment_link_id is None:
        raise ApiError("Campaign not found", status_code=404)
    return await _owner_view(db, g, with_list=True)


class SuspendIn(CamelModel):
    reason: str


@admin_router.post("/contributions/{campaign_id}/suspend")
async def admin_suspend(campaign_id: str, body: SuspendIn, _ctx: AdminContext = Depends(require("compliance.manage")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    """Fraud or a complaint upheld: no more contributions (danger code + reason). Money already received stays
    in the organiser's wallet — freeze the account separately if needed."""
    import uuid

    if len((body.reason or "").strip()) < 10:
        raise ApiError("Give the reason (at least 10 characters)")
    g = await db.get(ContributionGroup, uuid.UUID(campaign_id))
    if g is None or g.payment_link_id is None:
        raise ApiError("Campaign not found", status_code=404)
    await campaigns.close(db, g, by="admin", reason=body.reason)
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, g.creator_id, NotificationType.ALERT, "Campaign suspended",
        f"BukkaPay suspended {g.title}: {body.reason.strip()[:200]}", related_id=str(g.id), related_type="contribution")
    return await _owner_view(db, g)
