"""Email one-time codes through Supabase Auth.

Supabase generates the code and sends it through the project's SMTP
settings. Configure Resend as that SMTP provider in the Supabase dashboard
(Authentication → Emails → SMTP Settings: smtp.resend.com, port 465, user
"resend", password = a Resend API key, sender on a verified domain), and put
``{{ .Token }}`` in the "Magic Link" email template so the email carries a
6-digit code rather than a link.

The backend talks to Supabase server-side, so the app only ever sees
BukkaPay's own session token, and BukkaPay decides what a verified code
grants.
"""

import base64
import json
import re

import httpx

from app.core import sandbox
from app.core.config import get_settings


class SupabaseAuthUnavailable(Exception):
    """Supabase URL/key not configured."""


def _api_key() -> str | None:
    s = get_settings()
    return s.supabase_anon_key or s.supabase_service_role_key


def _project_url() -> str | None:
    """SUPABASE_URL, or the project URL read from the key itself: Supabase's
    JWT keys carry the project ref, so a missing SUPABASE_URL can't silently
    switch email codes off again (it did once, and no sign-up got a code)."""
    s = get_settings()
    if s.supabase_url:
        return s.supabase_url.rstrip("/")
    key = _api_key()
    if not key or key.count(".") != 2:
        return None
    try:
        payload = key.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        return None
    ref = claims.get("ref") if isinstance(claims, dict) else None
    if isinstance(ref, str) and re.fullmatch(r"[a-z0-9]{10,40}", ref):
        return f"https://{ref}.supabase.co"
    return None


def is_configured() -> bool:
    return sandbox.enabled() or bool(_api_key() and _project_url())


def _endpoint(path: str) -> tuple[str, dict]:
    if not is_configured():
        raise SupabaseAuthUnavailable("Supabase Auth is not configured (SUPABASE_URL / SUPABASE_ANON_KEY)")
    key = _api_key()
    return f"{_project_url()}/auth/v1/{path}", {"apikey": key, "Authorization": f"Bearer {key}"}


async def send_email_otp(email: str) -> None:
    """Ask Supabase to email a one-time code. `create_user` lets Supabase keep
    its own auth record for the address; BukkaPay accounts stay in our DB."""
    if sandbox.enabled():
        return  # sandbox: no email is sent; the code is always sandbox.CODE
    url, headers = _endpoint("otp")
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(url, headers=headers, json={"email": email, "create_user": True})
    if r.status_code == 429:
        raise RuntimeError("rate_limited")
    r.raise_for_status()


async def verify_email_otp(email: str, code: str) -> bool:
    """True only if Supabase accepts the code for this email."""
    if sandbox.enabled():
        return code == sandbox.CODE
    url, headers = _endpoint("verify")
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.post(url, headers=headers, json={"type": "email", "email": email, "token": code})
    if r.status_code >= 500:
        r.raise_for_status()
    if r.status_code != 200:
        return False
    user = (r.json() or {}).get("user") or {}
    return (user.get("email") or "").lower() == email.lower()
