"""Outbound webhooks to merchants' own systems.

Events are queued through the transactional outbox (so they are only sent
for payments that actually committed) and signed with the endpoint's
secret: ``X-BukkaPay-Signature: t=<unix>,v1=<hmac_sha256(secret, "<t>.<body>")>``.
"""

import hashlib
import hmac
import json
import secrets
import time
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.platform import MerchantWebhookEndpoint
from app.network import outbox

EVENTS = ("payment.succeeded", "refund.succeeded", "payout.submitted", "payment_link.paid",
          # marketplace & subscriptions
          "order.paid", "order.completed", "payment.refunded",
          "subscription.created", "subscription.renewed", "subscription.cancelled", "subscription.payment_failed",
          "subscription.expired", "payout.completed", "payout.failed", "ping",
          # POS Connect (merchant-presented dynamic QR at retail checkouts)
          "pos.payment.pending", "pos.payment.succeeded", "pos.payment.failed", "pos.payment.expired",
          "pos.payment.cancelled", "pos.refund.succeeded", "pos.refund.failed")


async def emit(db: AsyncSession, merchant_id: uuid.UUID, event: str, data: dict) -> int:
    from app.models.developer import WebhookDelivery

    endpoints = (await db.execute(select(MerchantWebhookEndpoint).where(
        MerchantWebhookEndpoint.merchant_id == merchant_id, MerchantWebhookEndpoint.active.is_(True)))).scalars()
    queued = 0
    for ep in endpoints:
        if ep.events and event not in ep.events:
            continue
        event_id = "evt_" + secrets.token_hex(10)
        # The delivery history row is part of the business transaction: no payment, no event.
        delivery = WebhookDelivery(merchant_id=merchant_id, endpoint_id=ep.id, event_id=event_id, event_type=event,
                                   payload=data, status="pending", attempts=0)
        db.add(delivery)
        await db.flush()
        await outbox.enqueue(db, "merchant.webhook", {
            "endpoint_id": str(ep.id), "event_id": event_id, "type": event, "data": data,
            "delivery_id": str(delivery.id),
        })
        queued += 1
    return queued


def sign(secret: str, body: bytes, timestamp: int) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


async def deliver(db: AsyncSession, payload: dict, *, attempt: int = 1, max_attempts: int = 10) -> None:
    endpoint = await db.get(MerchantWebhookEndpoint, uuid.UUID(payload["endpoint_id"]))
    if endpoint is None or not endpoint.active:
        return
    body = json.dumps({"id": payload["event_id"], "type": payload["type"], "data": payload["data"]}).encode()
    headers = {"Content-Type": "application/json",
               "X-BukkaPay-Signature": sign(endpoint.secret, body, int(time.time()))}
    code, error = None, None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(endpoint.url, content=body, headers=headers)
        code = response.status_code
        if code >= 300:
            error = f"merchant endpoint returned {code}"
    except httpx.HTTPError as e:
        error = f"{type(e).__name__}: could not reach the endpoint"
    await _record_attempt(payload.get("delivery_id"), attempt=attempt, code=code, error=error,
                          dead=error is not None and attempt >= max_attempts)
    if error:
        raise RuntimeError(error)


async def _record_attempt(delivery_id: str | None, *, attempt: int, code: int | None, error: str | None,
                          dead: bool) -> None:
    """Own transaction: a failed attempt rolls back the outbox handler, but its record must stay."""
    if not delivery_id:
        return
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.db.base import get_session_factory
    from app.models.developer import WebhookDelivery

    now = datetime.now(UTC)
    values = {"attempts": attempt, "last_status_code": code, "last_error": (error or None) and error[:300],
              "last_attempt_at": now}
    if error is None:
        values.update(status="succeeded", delivered_at=now)
    elif dead:
        values["status"] = "failed"
    async with get_session_factory()() as s:
        await s.execute(update(WebhookDelivery).where(WebhookDelivery.id == uuid.UUID(delivery_id)).values(**values))
        await s.commit()
