"""BulkSMS JSON API (https://www.bulksms.com/developer/json/v1/).

Only the HTTP calls live here. Recording, settings, limits and delivery
reports are app.sms.service; callers send through `app.sms.service.send`.
Message bodies are never logged: they can carry one-time codes.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.config import get_settings
from app.core.logging import log

API = "https://api.bulksms.com/v1"


class SmsUnavailable(RuntimeError):
    """The SMS could not be handed to BulkSMS (not configured, refused, or unreachable)."""

    def __init__(self, reason: str, detail: str | None = None):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass
class Sent:
    message_id: str | None
    status: str  # accepted | scheduled | sent | delivered (lower case)
    status_detail: str | None = None
    credits: float | None = None


def is_configured() -> bool:
    s = get_settings()
    return bool(s.bulksms_token_id and s.bulksms_token_secret)


def mask(phone: str | None) -> str:
    p = phone or ""
    return f"{p[:4]}•••{p[-3:]}" if len(p) >= 7 else "•••"


def _auth() -> tuple[str, str]:
    s = get_settings()
    return (s.bulksms_token_id or "", s.bulksms_token_secret or "")


def parse_status(msg: dict) -> tuple[str, str | None]:
    st = msg.get("status") or {}
    kind = (st.get("type") or "ACCEPTED").upper()
    sub = st.get("subtype")
    return kind.lower(), "/".join(x for x in (kind, sub) if x) or None


def _credits(msg: dict) -> float | None:
    cost = msg.get("creditCost")
    try:
        return float(cost) if cost is not None else None
    except (TypeError, ValueError):
        return None


async def send_sms(to: str, body: str, *, purpose: str = "general", sender: str | None = None,
                   routing_group: str | None = None) -> Sent:
    if not is_configured():
        raise SmsUnavailable("not_configured", "BULKSMS_TOKEN_ID / BULKSMS_TOKEN_SECRET are not set")
    payload: dict = {"to": to, "body": body}
    # Accounts without an approved sender ID have messages refused unless they
    # come from a BulkSMS reply number (FAILED.NOT_SENT, nothing charged).
    payload["from"] = sender.strip() if (sender or "").strip() else {"type": "REPLIABLE"}
    routing = (routing_group or "").strip().upper()
    if routing in ("ECONOMY", "STANDARD", "PREMIUM"):
        payload["routingGroup"] = routing
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(f"{API}/messages", params={"auto-unicode": "true"}, auth=_auth(), json=payload)
    except httpx.HTTPError as e:
        log.error("sms_send_error", to=mask(to), purpose=purpose, error=type(e).__name__)
        raise SmsUnavailable("unreachable", type(e).__name__) from e
    if resp.status_code not in (200, 201):
        try:
            detail = resp.json().get("detail") or resp.json().get("title")
        except Exception:
            detail = None
        log.error("sms_send_refused", to=mask(to), purpose=purpose, status=resp.status_code, detail=str(detail)[:200])
        raise SmsUnavailable("refused", f"{resp.status_code}: {str(detail or '')[:300]}")
    try:
        data = resp.json()
    except ValueError:
        data = None
    msg = data[0] if isinstance(data, list) and data else (data if isinstance(data, dict) else {})
    status, detail = parse_status(msg)
    if status == "failed":
        log.error("sms_send_failed", to=mask(to), purpose=purpose, detail=detail)
        raise SmsUnavailable("failed", detail)
    log.info("sms_sent", to=mask(to), purpose=purpose, message_id=msg.get("id"), status=status)
    return Sent(message_id=str(msg["id"]) if msg.get("id") else None, status=status, status_detail=detail,
                credits=_credits(msg))


async def get_message(message_id: str) -> dict | None:
    """The message as BulkSMS sees it now (status, cost), or None if unknown."""
    if not is_configured():
        return None
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{API}/messages/{message_id}", auth=_auth())
    if resp.status_code != 200:
        return None
    return resp.json()


async def get_profile() -> dict | None:
    """Account profile: credits balance, username. None when unavailable."""
    if not is_configured():
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{API}/profile", auth=_auth())
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    return resp.json()
