"""Text messages: one place to send, record and follow every SMS (BulkSMS).

- `send` applies the admin's SMS settings (paused, sender ID, routing),
  hands the message to BulkSMS and records it in `sms_messages` in its own
  transaction, so a failed send is on record even when the request that
  wanted it fails.
- Delivery reports and replies arrive at the BulkSMS webhook
  (POST /api/webhooks/bulksms/{secret}); each is kept in `sms_events` and
  moves its message forward (never backwards).
- Admins see all of it at /sms in the admin panel.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.core.redis import get_redis
from app.integrations import bulksms
from app.models.sms import SmsEvent, SmsMessage
from app.models.user import User

CONFIG_KEY = "sms:config"
DEFAULT_CONFIG = {
    "enabled": True,              # off = no texts at all (codes can't be sent)
    "senderId": None,             # overrides BULKSMS_SENDER; empty = BulkSMS reply number
    "routingGroup": None,         # overrides BULKSMS_ROUTING_GROUP
    "maxPerUserPerHour": 5,       # verification codes per account
    "maxPerNumberPerDay": 8,      # verification codes per number
}
ROUTING_GROUPS = ("ECONOMY", "STANDARD", "PREMIUM")
STATUS_RANK = {"accepted": 1, "scheduled": 1, "sent": 2, "delivered": 3, "failed": 3, "not_sent": 3}
PURPOSES = ("phone_verification", "contact_change", "phone_changed", "email_changed", "admin_test", "reply", "general")


# ─── settings ────────────────────────────────────────────────────────────────


async def get_config() -> dict:
    raw = await get_redis().get(CONFIG_KEY)
    cfg = dict(DEFAULT_CONFIG)
    if raw:
        try:
            cfg.update({k: v for k, v in json.loads(raw).items() if k in DEFAULT_CONFIG})
        except ValueError:
            pass
    return cfg


async def update_config(changes: dict) -> dict:
    cfg = await get_config()
    for key, value in changes.items():
        if key not in DEFAULT_CONFIG or value is None and key in ("enabled", "maxPerUserPerHour", "maxPerNumberPerDay"):
            continue
        if key == "enabled":
            cfg[key] = bool(value)
        elif key == "senderId":
            v = (value or "").strip()
            if v and not (v.isalnum() and len(v) <= 11 or v.lstrip("+").isdigit() and len(v) <= 16):
                raise ApiError("A sender ID is up to 11 letters/digits, or a phone number")
            cfg[key] = v or None
        elif key == "routingGroup":
            v = (value or "").strip().upper()
            if v and v not in ROUTING_GROUPS:
                raise ApiError("Routing group must be ECONOMY, STANDARD or PREMIUM")
            cfg[key] = v or None
        else:
            n = int(value)
            if not 1 <= n <= 100:
                raise ApiError("Limits must be between 1 and 100")
            cfg[key] = n
    await get_redis().set(CONFIG_KEY, json.dumps(cfg))
    return cfg


def _sender(cfg: dict) -> str | None:
    return cfg.get("senderId") or (get_settings().bulksms_sender or None)


def _routing(cfg: dict) -> str | None:
    return cfg.get("routingGroup") or (get_settings().bulksms_routing_group or None)


# ─── sending ────────────────────────────────────────────────────────────────


async def _record(**fields) -> uuid.UUID | None:
    """Write one row in its own transaction (survives the caller's rollback)."""
    from app.db.base import get_session_factory

    try:
        async with get_session_factory()() as db:
            row = SmsMessage(**fields)
            db.add(row)
            await db.commit()
            return row.id
    except Exception as e:  # the log must never break sending
        log.error("sms_record_failed", error=type(e).__name__, detail=str(e)[:300])
        return None


async def send(to: str, body: str, *, purpose: str = "general", user_id: uuid.UUID | None = None,
               secret: bool = False) -> bulksms.Sent:
    """Send and record. `secret=True` (one-time codes) keeps the body out of the log.
    Raises bulksms.SmsUnavailable when it can't be sent (recorded as failed/not sent)."""
    cfg = await get_config()
    stored_body = None if secret else body
    if not cfg["enabled"]:
        await _record(user_id=user_id, to_number=to, purpose=purpose, body=stored_body, status="not_sent",
                      error="SMS paused by an admin", direction="out", provider="bulksms")
        raise bulksms.SmsUnavailable("paused", "SMS paused by an admin")
    try:
        sent = await bulksms.send_sms(to, body, purpose=purpose, sender=_sender(cfg), routing_group=_routing(cfg))
    except bulksms.SmsUnavailable as e:
        await _record(user_id=user_id, to_number=to, purpose=purpose, body=stored_body,
                      status="failed" if e.reason == "failed" else "not_sent",
                      error=f"{e.reason}: {e.detail}" if e.detail else e.reason, direction="out", provider="bulksms")
        raise
    await _record(user_id=user_id, to_number=to, purpose=purpose, body=stored_body, status=sent.status,
                  status_detail=sent.status_detail, provider_message_id=sent.message_id,
                  credits=Decimal(str(sent.credits)) if sent.credits is not None else None,
                  status_updated_at=datetime.now(UTC), direction="out", provider="bulksms",
                  from_number=_sender(cfg))
    return sent


# ─── delivery reports ───────────────────────────────────────────────────────


def _apply(msg: SmsMessage, status: str, detail: str | None, credits=None) -> bool:
    """Move the message forward to `status`; never backwards. True if it changed."""
    status = (status or "").lower()
    if STATUS_RANK.get(status, 0) < STATUS_RANK.get(msg.status, 0):
        return False
    if status == msg.status and detail == msg.status_detail:
        return False
    now = datetime.now(UTC)
    msg.status, msg.status_detail, msg.status_updated_at = status, detail, now
    if status == "delivered" and msg.delivered_at is None:
        msg.delivered_at = now
    if status == "failed":
        msg.error = detail
    if credits is not None:
        msg.credits = Decimal(str(credits))
    return True


async def handle_webhook(db: AsyncSession, payload) -> dict:
    """BulkSMS posts a JSON array of message objects: status reports for messages
    we sent (type SENT) and replies to our reply number (type RECEIVED)."""
    items = payload if isinstance(payload, list) else [payload]
    applied = received = unknown = 0
    now = datetime.now(UTC)
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = str(item["id"]) if item.get("id") is not None else None
        if (item.get("type") or "").upper() == "RECEIVED":
            if pid and (await db.execute(select(SmsMessage.id).where(SmsMessage.provider_message_id == pid))).first():
                continue  # a replayed reply
            sender = str(item.get("from") or "")
            number = sender if sender.startswith("+") else (f"+{sender}" if sender.isdigit() else sender)
            owner = (await db.execute(select(User.id).where(User.phone == number, User.deleted_at.is_(None))
                                      .order_by(User.phone_verified_at.is_(None)))).scalars().first()
            row = SmsMessage(direction="in", user_id=owner, to_number=str(item.get("to") or ""), from_number=number,
                             purpose="reply", body=(item.get("body") or "")[:2000], provider="bulksms",
                             provider_message_id=pid, status="received", status_updated_at=now)
            db.add(row)
            await db.flush()
            db.add(SmsEvent(sms_message_id=row.id, provider_message_id=pid, source="webhook", kind="received",
                            status="received", applied=True, payload=item, received_at=now))
            received += 1
            continue
        status, detail = bulksms.parse_status(item)
        msg = (await db.execute(select(SmsMessage).where(SmsMessage.provider_message_id == pid))).scalar_one_or_none() \
            if pid else None
        changed = _apply(msg, status, detail, bulksms._credits(item)) if msg is not None else False
        db.add(SmsEvent(sms_message_id=msg.id if msg else None, provider_message_id=pid, source="webhook",
                        kind="status" if msg else "unknown", status=status, status_detail=detail, applied=changed,
                        payload=item, received_at=now))
        applied += int(changed)
        unknown += int(msg is None)
    await db.flush()
    await get_redis().set("sms:last_report_at", now.isoformat())
    return {"applied": applied, "received": received, "unknown": unknown}


async def refresh(db: AsyncSession, message_id: str) -> SmsMessage:
    msg = await _get(db, message_id)
    if not msg.provider_message_id:
        raise ApiError("BulkSMS never accepted this message, so it has no status to look up")
    data = await bulksms.get_message(msg.provider_message_id)
    if data is None:
        raise ApiError("BulkSMS didn't return this message (not configured, or unknown to BulkSMS)", status_code=502)
    status, detail = bulksms.parse_status(data)
    changed = _apply(msg, status, detail, bulksms._credits(data))
    db.add(SmsEvent(sms_message_id=msg.id, provider_message_id=msg.provider_message_id, source="lookup",
                    kind="status", status=status, status_detail=detail, applied=changed, payload=data,
                    received_at=datetime.now(UTC)))
    await db.flush()
    return msg


# ─── admin views ────────────────────────────────────────────────────────────


async def _get(db: AsyncSession, message_id: str) -> SmsMessage:
    try:
        mid = uuid.UUID(str(message_id))
    except ValueError:
        raise ApiError("Message not found", status_code=404) from None
    msg = await db.get(SmsMessage, mid)
    if msg is None:
        raise ApiError("Message not found", status_code=404)
    return msg


def present(m: SmsMessage, user: User | None = None) -> dict:
    return {
        "id": str(m.id), "direction": m.direction, "userId": str(m.user_id) if m.user_id else None,
        "userName": user.name if user else None, "to": m.to_number, "from": m.from_number, "purpose": m.purpose,
        "body": m.body, "status": m.status, "statusDetail": m.status_detail, "error": m.error,
        "providerMessageId": m.provider_message_id, "credits": str(m.credits) if m.credits is not None else None,
        "createdAt": m.created_at.isoformat() if m.created_at else None,
        "statusUpdatedAt": m.status_updated_at.isoformat() if m.status_updated_at else None,
        "deliveredAt": m.delivered_at.isoformat() if m.delivered_at else None,
    }


async def list_messages(db: AsyncSession, *, page: int = 1, limit: int = 50, status: str | None = None,
                        purpose: str | None = None, direction: str | None = None, q: str | None = None,
                        user_id: str | None = None) -> dict:
    stmt = select(SmsMessage, User).join(User, User.id == SmsMessage.user_id, isouter=True)
    if status:
        stmt = stmt.where(SmsMessage.status == status)
    if purpose:
        stmt = stmt.where(SmsMessage.purpose == purpose)
    if direction:
        stmt = stmt.where(SmsMessage.direction == direction)
    if user_id:
        try:
            stmt = stmt.where(SmsMessage.user_id == uuid.UUID(user_id))
        except ValueError:
            raise ApiError("Invalid user") from None
    if q and q.strip():
        needle = f"%{q.strip()}%"
        stmt = stmt.where(or_(SmsMessage.to_number.ilike(needle), SmsMessage.from_number.ilike(needle),
                              SmsMessage.provider_message_id.ilike(needle), User.name.ilike(needle),
                              User.email.ilike(needle)))
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(SmsMessage.created_at.desc()).offset((page - 1) * limit).limit(limit))).all()
    return {"items": [present(m, u) for m, u in rows], "total": total, "page": page,
            "pages": max(1, -(-total // limit))}


async def list_events(db: AsyncSession, *, page: int = 1, limit: int = 50) -> dict:
    total = (await db.execute(select(func.count(SmsEvent.id)))).scalar_one()
    rows = (await db.execute(select(SmsEvent, SmsMessage).join(SmsMessage, SmsMessage.id == SmsEvent.sms_message_id,
                                                               isouter=True)
                             .order_by(SmsEvent.received_at.desc()).offset((page - 1) * limit).limit(limit))).all()
    return {
        "items": [{
            "id": str(e.id), "source": e.source, "kind": e.kind, "status": e.status, "statusDetail": e.status_detail,
            "applied": e.applied, "providerMessageId": e.provider_message_id,
            "messageId": str(e.sms_message_id) if e.sms_message_id else None,
            "to": m.to_number if m else None, "purpose": m.purpose if m else None,
            "receivedAt": e.received_at.isoformat(), "payload": e.payload,
        } for e, m in rows],
        "total": total, "page": page, "pages": max(1, -(-total // limit)),
    }


async def overview(db: AsyncSession) -> dict:
    s = get_settings()
    now = datetime.now(UTC)
    day, week = now - timedelta(days=1), now - timedelta(days=7)

    async def counts(since: datetime) -> dict:
        rows = (await db.execute(select(SmsMessage.status, func.count()).where(
            SmsMessage.direction == "out", SmsMessage.created_at >= since).group_by(SmsMessage.status))).all()
        return {status: n for status, n in rows}

    c24, c7 = await counts(day), await counts(week)
    sent7 = sum(c7.values())
    delivered7 = c7.get("delivered", 0)
    final7 = delivered7 + c7.get("failed", 0) + c7.get("not_sent", 0)
    credits7 = (await db.execute(select(func.coalesce(func.sum(SmsMessage.credits), 0)).where(
        SmsMessage.direction == "out", SmsMessage.created_at >= week))).scalar_one()
    replies7 = (await db.execute(select(func.count(SmsMessage.id)).where(
        SmsMessage.direction == "in", SmsMessage.created_at >= week))).scalar_one()
    by_purpose = dict((await db.execute(select(SmsMessage.purpose, func.count()).where(
        SmsMessage.direction == "out", SmsMessage.created_at >= week).group_by(SmsMessage.purpose))).all())
    profile = await bulksms.get_profile()
    balance = None
    if profile and isinstance(profile.get("credits"), dict):
        balance = profile["credits"].get("balance")
    last_report = await get_redis().get("sms:last_report_at")
    verified = (await db.execute(select(func.count(User.id)).where(
        User.phone_verified_at.is_not(None), User.deleted_at.is_(None)))).scalar_one()
    with_phone = (await db.execute(select(func.count(User.id)).where(
        User.phone.is_not(None), User.deleted_at.is_(None)))).scalar_one()
    return {
        "configured": bulksms.is_configured(),
        "webhookConfigured": bool(s.bulksms_webhook_secret),
        "webhookPath": "/api/webhooks/bulksms/<BULKSMS_WEBHOOK_SECRET>",
        "apiBaseUrl": s.api_base_url,
        "account": {"username": profile.get("username") if profile else None, "credits": balance},
        "config": await get_config(),
        "envSender": s.bulksms_sender or None, "envRoutingGroup": s.bulksms_routing_group or None,
        "last24h": {"sent": sum(c24.values()), "delivered": c24.get("delivered", 0),
                    "failed": c24.get("failed", 0) + c24.get("not_sent", 0)},
        "last7d": {"sent": sent7, "delivered": delivered7,
                   "failed": c7.get("failed", 0) + c7.get("not_sent", 0),
                   "pending": sent7 - final7, "deliveryRate": round(delivered7 / final7 * 100, 1) if final7 else None,
                   "credits": str(credits7), "replies": replies7, "byPurpose": by_purpose},
        "lastReportAt": last_report,
        "phones": {"withNumber": with_phone, "verified": verified},
    }
