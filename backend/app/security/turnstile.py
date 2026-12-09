"""Cloudflare Turnstile: a "human check" on the sign-in / sign-up / forgot-password forms of BukkaPay's websites.

Enforced only when TURNSTILE_SECRET_KEY is set, and only for requests from the web apps that show the widget
(merchant, admin, boardroom: their Origin). The mobile apps can't show it; they rely on per-account lockouts, PIN
lockouts and automatic IP blocking. A token sent from anywhere is always verified. Tokens are one-time (Cloudflare).
"""
from __future__ import annotations

import httpx
from fastapi import Request

from app.core.client_ip import client_ip
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
HEADER = "x-turnstile-token"
WIDGET_ORIGINS = ("https://merchant.bukkapay.com", "https://admin.bukkapay.com", "https://board.bukkapay.com")


async def verify(token: str, ip: str | None) -> bool:
    secret = get_settings().turnstile_secret_key
    try:
        async with httpx.AsyncClient(timeout=8) as http:
            r = await http.post(VERIFY_URL, data={"secret": secret, "response": token, **({"remoteip": ip} if ip else {})})
        ok = bool(r.json().get("success"))
        if not ok:
            log.info("turnstile_failed", codes=r.json().get("error-codes"))
        return ok
    except Exception as e:  # noqa: BLE001 — Cloudflare unreachable: don't lock people out of signing in
        log.warning("turnstile_unreachable", error=str(e)[:200])
        return True


async def human_check(request: Request) -> None:
    """FastAPI dependency for the protected forms."""
    if not get_settings().turnstile_secret_key:
        return
    token = (request.headers.get(HEADER) or "").strip()
    origin = (request.headers.get("origin") or "").rstrip("/")
    if not token:
        if origin in WIDGET_ORIGINS:
            err = ApiError("Please complete the security check and try again.", status_code=403)
            err.code = "human_check_required"  # type: ignore[attr-defined]
            raise err
        return
    if len(token) > 2048 or not await verify(token, client_ip(request)):
        err = ApiError("The security check didn't pass. Please refresh the page and try again.", status_code=403)
        err.code = "human_check_failed"  # type: ignore[attr-defined]
        raise err
