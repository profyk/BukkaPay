"""Developer platform: scoped API keys (live / test), rotation, request logs, webhook delivery history and replay.

Keys:  `bkp_<prefix>_<secret>`; only a SHA-256 of the secret is stored. A key carries scopes; every merchant-API
       route names the scope it needs. Keys made before scopes existed keep exactly what they could do then
       (checkout links). Test keys work only outside production (sandbox / staging deployments); production
       refuses them rather than pretending to simulate payments.
       Rotation issues a new secret with the same scopes and lets the old one work for 24 hours.
Logs:  every merchant-API call (method, path, status, time, key prefix, IP) — never bodies or secrets.
Hooks: every event × endpoint is a WebhookDelivery; the outbox retries with back-off and the last failure is the
       dead letter. The merchant (or an admin) can replay it: a new delivery with the SAME event id, so
       receivers that de-duplicate on the id process it once.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.developer import ApiRequestLog, WebhookDelivery
from app.models.merchant import Merchant
from app.models.platform import MerchantApiKey, MerchantWebhookEndpoint

SCOPES = {
    "checkout:read": "Read checkout links and subscription sessions",
    "checkout:write": "Create checkout links and subscription sessions",
    "orders:read": "Read marketplace orders",
    "orders:write": "Mark orders delivered",
    "refunds:write": "Refund orders",
    "subscriptions:read": "Read subscriptions and invoices",
    "subscriptions:write": "Cancel subscriptions",
    "reports:read": "Read transactions and reports",
    "pos:read": "POS Connect: read checkout payments and refunds",
    "pos:write": "POS Connect: create, show and cancel checkout payments",
    "pos:refund": "POS Connect: refund checkout payments",
}
LEGACY_SCOPES = ["checkout:read", "checkout:write"]
ROTATION_GRACE = timedelta(hours=24)
LOG_RETENTION_DAYS = 90


def clean_scopes(scopes: list[str] | None) -> list[str]:
    chosen = sorted(set(scopes or LEGACY_SCOPES))
    unknown = [s for s in chosen if s not in SCOPES]
    if unknown:
        raise ApiError(f"Unknown scopes: {', '.join(unknown)}")
    return chosen


def key_scopes(key: MerchantApiKey) -> list[str]:
    return list(key.scopes) if key.scopes else list(LEGACY_SCOPES)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


async def issue(db: AsyncSession, merchant: Merchant, *, label: str | None, scopes: list[str] | None,
                mode: str = "live") -> tuple[MerchantApiKey, str]:
    if mode not in ("live", "test"):
        raise ApiError("Mode is live or test")
    if mode == "test" and get_settings().is_production:
        raise ApiError("Test keys are for the BukkaPay sandbox, not production", status_code=403)
    prefix, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    key = MerchantApiKey(merchant_id=merchant.id, prefix=prefix, key_hash=_hash(secret), label=(label or "")[:80] or None,
                         scopes=clean_scopes(scopes), mode=mode)
    db.add(key)
    await db.flush()
    return key, f"bkp_{prefix}_{secret}"


async def rotate(db: AsyncSession, merchant: Merchant, key_id) -> tuple[MerchantApiKey, str]:
    old = await own_key(db, merchant, key_id)
    if old.revoked_at is not None:
        raise ApiError("This key is revoked")
    new, plain = await issue(db, merchant, label=old.label, scopes=key_scopes(old), mode=old.mode or "live")
    grace = datetime.now(UTC) + ROTATION_GRACE
    old.expires_at = min(old.expires_at, grace) if old.expires_at else grace
    await db.flush()
    return new, plain


async def own_key(db: AsyncSession, merchant: Merchant, key_id) -> MerchantApiKey:
    try:
        kid = uuid.UUID(str(key_id))
    except ValueError:
        raise ApiError("Key not found", status_code=404) from None
    key = await db.get(MerchantApiKey, kid)
    if key is None or key.merchant_id != merchant.id:
        raise ApiError("Key not found", status_code=404)
    return key


async def authenticate(db: AsyncSession, token: str) -> tuple[Merchant, MerchantApiKey]:
    try:
        _, prefix, secret = token.split("_", 2)
    except ValueError:
        raise ApiError("Invalid API key", status_code=401) from None
    key = (await db.execute(select(MerchantApiKey).where(MerchantApiKey.prefix == prefix))).scalar_one_or_none()
    now = datetime.now(UTC)
    if (key is None or key.revoked_at is not None or (key.expires_at and key.expires_at <= now)
            or not secrets.compare_digest(key.key_hash, _hash(secret))):
        raise ApiError("Invalid API key", status_code=401)
    if (key.mode or "live") == "test" and get_settings().is_production:
        raise ApiError("Test keys work only against the BukkaPay sandbox", status_code=401)
    merchant = await db.get(Merchant, key.merchant_id)
    if merchant is None:
        raise ApiError("Invalid API key", status_code=401)
    key.last_used_at = now
    return merchant, key


def require_scope(key: MerchantApiKey, scope: str) -> None:
    if scope not in key_scopes(key):
        raise ApiError(f"This API key doesn't have the {scope} scope", status_code=403)


def present_key(k: MerchantApiKey) -> dict:
    return {"id": str(k.id), "prefix": k.prefix, "label": k.label, "mode": k.mode or "live", "scopes": key_scopes(k),
            "createdAt": k.created_at.isoformat(), "revokedAt": k.revoked_at.isoformat() if k.revoked_at else None,
            "expiresAt": k.expires_at.isoformat() if k.expires_at else None,
            "lastUsedAt": k.last_used_at.isoformat() if k.last_used_at else None}


# ─── request logs ───────────────────────────────────────────────────────────


async def log_request(*, merchant_id, key_id, prefix, method: str, path: str, status_code: int, duration_ms: int,
                      ip: str | None, error: str | None) -> None:
    """Own transaction: the log stays even when the request failed."""
    from app.core.logging import log
    from app.db.base import get_session_factory

    try:
        async with get_session_factory()() as db:
            db.add(ApiRequestLog(merchant_id=merchant_id, api_key_id=key_id, key_prefix=prefix, method=method,
                                 path=path[:500], status_code=status_code, duration_ms=duration_ms,
                                 ip=(ip or "")[:64] or None, error=(error or "")[:300] or None))
            await db.commit()
    except Exception as e:
        log.warning("api_request_log_failed", error=type(e).__name__)


async def usage(db: AsyncSession, merchant_id, days: int = 30) -> dict:
    since = datetime.now(UTC) - timedelta(days=days)
    base = select(ApiRequestLog).where(ApiRequestLog.merchant_id == merchant_id, ApiRequestLog.created_at >= since)
    by_day = (await db.execute(select(func.date_trunc("day", ApiRequestLog.created_at).label("d"), func.count(),
                                      func.count().filter(ApiRequestLog.status_code >= 400))
                               .where(ApiRequestLog.merchant_id == merchant_id, ApiRequestLog.created_at >= since)
                               .group_by("d").order_by("d"))).all()
    recent = (await db.execute(base.order_by(ApiRequestLog.created_at.desc()).limit(100))).scalars().all()
    return {
        "days": [{"day": d.date().isoformat(), "requests": n, "errors": e} for d, n, e in by_day],
        "recent": [{"at": r.created_at.isoformat(), "method": r.method, "path": r.path, "status": r.status_code,
                    "ms": r.duration_ms, "key": r.key_prefix, "error": r.error} for r in recent],
    }


async def prune_logs(db: AsyncSession) -> int:
    from sqlalchemy import delete

    cutoff = datetime.now(UTC) - timedelta(days=LOG_RETENTION_DAYS)
    result = await db.execute(delete(ApiRequestLog).where(ApiRequestLog.created_at < cutoff))
    return result.rowcount or 0


# ─── webhook deliveries ─────────────────────────────────────────────────────


def present_delivery(d: WebhookDelivery, url: str | None = None) -> dict:
    return {"id": str(d.id), "eventId": d.event_id, "type": d.event_type, "status": d.status, "attempts": d.attempts,
            "lastStatusCode": d.last_status_code, "lastError": d.last_error, "url": url,
            "createdAt": d.created_at.isoformat() if d.created_at else None,
            "lastAttemptAt": d.last_attempt_at.isoformat() if d.last_attempt_at else None,
            "deliveredAt": d.delivered_at.isoformat() if d.delivered_at else None,
            "replayOf": str(d.replay_of) if d.replay_of else None, "replayedBy": d.replayed_by, "payload": d.payload}


async def deliveries(db: AsyncSession, *, merchant_id=None, status: str | None = None, limit: int = 100) -> list[dict]:
    stmt = select(WebhookDelivery, MerchantWebhookEndpoint.url).join(
        MerchantWebhookEndpoint, MerchantWebhookEndpoint.id == WebhookDelivery.endpoint_id)
    if merchant_id is not None:
        stmt = stmt.where(WebhookDelivery.merchant_id == merchant_id)
    if status:
        stmt = stmt.where(WebhookDelivery.status == status)
    rows = (await db.execute(stmt.order_by(WebhookDelivery.created_at.desc()).limit(limit))).all()
    return [present_delivery(d, url) for d, url in rows]


async def replay(db: AsyncSession, delivery_id, *, merchant_id=None, by: str) -> WebhookDelivery:
    from app.network import outbox

    try:
        did = uuid.UUID(str(delivery_id))
    except ValueError:
        raise ApiError("Delivery not found", status_code=404) from None
    original = await db.get(WebhookDelivery, did)
    if original is None or (merchant_id is not None and original.merchant_id != merchant_id):
        raise ApiError("Delivery not found", status_code=404)
    endpoint = await db.get(MerchantWebhookEndpoint, original.endpoint_id)
    if endpoint is None or not endpoint.active:
        raise ApiError("This endpoint is switched off; add it again to receive events")
    copy = WebhookDelivery(merchant_id=original.merchant_id, endpoint_id=original.endpoint_id,
                           event_id=original.event_id, event_type=original.event_type, payload=original.payload,
                           status="pending", attempts=0, replay_of=original.id, replayed_by=by[:60])
    db.add(copy)
    await db.flush()
    await outbox.enqueue(db, "merchant.webhook", {"endpoint_id": str(endpoint.id), "event_id": original.event_id,
                                                  "type": original.event_type, "data": original.payload,
                                                  "delivery_id": str(copy.id)})
    return copy


async def send_test(db: AsyncSession, merchant: Merchant, endpoint_id) -> WebhookDelivery:
    from app.network import outbox

    try:
        eid = uuid.UUID(str(endpoint_id))
    except ValueError:
        raise ApiError("Endpoint not found", status_code=404) from None
    endpoint = await db.get(MerchantWebhookEndpoint, eid)
    if endpoint is None or endpoint.merchant_id != merchant.id or not endpoint.active:
        raise ApiError("Endpoint not found", status_code=404)
    event_id = "evt_" + secrets.token_hex(10)
    data = {"message": "Test event from BukkaPay", "merchantId": str(merchant.id)}
    d = WebhookDelivery(merchant_id=merchant.id, endpoint_id=endpoint.id, event_id=event_id, event_type="ping",
                        payload=data, status="pending", attempts=0)
    db.add(d)
    await db.flush()
    await outbox.enqueue(db, "merchant.webhook", {"endpoint_id": str(endpoint.id), "event_id": event_id,
                                                  "type": "ping", "data": data, "delivery_id": str(d.id)})
    return d
