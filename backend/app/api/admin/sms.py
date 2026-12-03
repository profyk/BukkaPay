"""Admin: text messages (BulkSMS) — overview, message log, delivery reports,
settings and a test send. app.sms.service does the work."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.errors import ApiError
from app.db.deps import get_db
from app.integrations import bulksms
from app.schemas.base import CamelModel
from app.sms import service as sms

router = APIRouter(tags=["admin-sms"])


class SmsSettingsRequest(CamelModel):
    enabled: bool | None = None
    sender_id: str | None = None
    routing_group: str | None = None
    max_per_user_per_hour: int | None = None
    max_per_number_per_day: int | None = None


class TestSmsRequest(CamelModel):
    to: str
    message: str | None = None


@router.get("/sms/overview")
async def overview(_ctx: AdminContext = Depends(require("sms.view")), db: AsyncSession = Depends(get_db)) -> dict:
    return await sms.overview(db)


@router.get("/sms/messages")
async def messages(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None, max_length=16), purpose: str | None = Query(default=None, max_length=32),
    direction: str | None = Query(default=None, max_length=3), q: str | None = Query(default=None, max_length=120),
    user_id: str | None = Query(default=None, alias="userId", max_length=40),
    _ctx: AdminContext = Depends(require("sms.view")), db: AsyncSession = Depends(get_db),
) -> dict:
    return await sms.list_messages(db, page=page, limit=limit, status=status, purpose=purpose, direction=direction,
                                   q=q, user_id=user_id)


@router.get("/sms/events")
async def events(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    _ctx: AdminContext = Depends(require("sms.view")), db: AsyncSession = Depends(get_db),
) -> dict:
    return await sms.list_events(db, page=page, limit=limit)


@router.post("/sms/messages/{message_id}/refresh")
async def refresh(message_id: str, _ctx: AdminContext = Depends(require("sms.view")),
                  db: AsyncSession = Depends(get_db)) -> dict:
    """Ask BulkSMS for the message's status now (when a report never arrived)."""
    return sms.present(await sms.refresh(db, message_id))


@router.put("/sms/settings")
async def settings(body: SmsSettingsRequest, _ctx: AdminContext = Depends(require("sms.manage"))) -> dict:
    """Pause/resume texts, sender ID, routing group and code limits. Danger code + reason."""
    changes = body.model_dump(exclude_unset=True)
    mapping = {"enabled": "enabled", "sender_id": "senderId", "routing_group": "routingGroup",
               "max_per_user_per_hour": "maxPerUserPerHour", "max_per_number_per_day": "maxPerNumberPerDay"}
    return await sms.update_config({mapping[k]: v for k, v in changes.items()})


@router.post("/sms/test")
async def send_test(body: TestSmsRequest, ctx: AdminContext = Depends(require("sms.manage"))) -> dict:
    """Send one real text (uses BulkSMS credits) to check delivery end to end."""
    to = body.to.strip().replace(" ", "")
    digits = to.lstrip("+")
    if not to.startswith("+") or not digits.isdigit() or not 8 <= len(digits) <= 15:
        raise ApiError("Enter the number in international form, like +27821234567")
    text = (body.message or "").strip() or "BukkaPay test message: SMS delivery is working."
    if len(text) > 300:
        raise ApiError("Keep test messages under 300 characters")
    try:
        sent = await sms.send(to, text, purpose="admin_test")
    except bulksms.SmsUnavailable as e:
        raise ApiError(f"Not sent: {e.reason}" + (f" ({e.detail})" if e.detail else ""), status_code=502) from e
    return {"success": True, "messageId": sent.message_id, "status": sent.status}
