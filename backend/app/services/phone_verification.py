"""Mobile number verification: we text a 6-digit code (BulkSMS) and the customer
types it back.

- The code proves the customer holds the number. Until then the number does
  not count: nobody can find them by it when sending money.
- Changing a number goes through here too. The new number is held aside
  (Redis) and only replaces the old one when its code is confirmed; replacing
  a verified number needs the transaction PIN, and the old number is told.
- A verified number belongs to one open personal account (DB unique index).
  Unverified copies elsewhere don't block anyone: whoever proves it first
  keeps it.
- Codes are stored hashed, last 10 minutes, allow 5 tries, and sending is
  limited per account, per number and per IP (the route), because every
  text costs money.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.core.redis import get_redis
from app.integrations import bulksms
from app.models.user import User

CODE_TTL_SECONDS = 10 * 60
RESEND_SECONDS = 60
MAX_ATTEMPTS = 5
# Per-account and per-number send limits are admin settings (app.sms.service).

TAKEN = "This mobile number is already verified on another BukkaPay account."


def _key(user_id: uuid.UUID) -> str:
    return f"phoneotp:{user_id}"


def _hash(user_id: uuid.UUID, phone: str, code: str) -> str:
    secret = (get_settings().secret_key or "bukkapay-phone-otp").encode()
    return hmac.new(secret, f"{user_id}:{phone}:{code}".encode(), hashlib.sha256).hexdigest()


async def normalize(db: AsyncSession, user: User, phone: str) -> str:
    from app.governance import onboarding
    from app.models.platform import Country

    country = await db.get(Country, user.residence_country) if user.residence_country else None
    if country is None:
        digits = "".join(ch for ch in phone if ch.isdigit())
        if not phone.strip().startswith("+") or not 8 <= len(digits) <= 15:
            raise ApiError("Enter your mobile number with its country code, like +27 82 123 4567")
        return "+" + digits
    return onboarding.normalize_mobile(country.code, phone, country.dial_code)


async def _taken_by_other(db: AsyncSession, user: User, phone: str) -> bool:
    if user.account_type != "personal":
        return False
    row = (await db.execute(select(User.id).where(
        User.phone == phone, User.id != user.id, User.account_type == "personal",
        User.phone_verified_at.is_not(None), User.deleted_at.is_(None)))).first()
    return row is not None


async def _count(key: str, ttl: int) -> int:
    redis = get_redis()
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, ttl)
    return int(n)


async def send_code(db: AsyncSession, user: User, *, phone: str | None = None, pin: str | None = None) -> dict:
    """Text a code to `phone` (a new number) or, without one, to the number on the account."""
    target = await normalize(db, user, phone) if (phone or "").strip() else user.phone
    if not target:
        raise ApiError("Add your mobile number first")
    if target == user.phone and user.phone_verified:
        raise ApiError("This number is already verified")
    if target != user.phone and user.phone_verified and user.transaction_pin:
        # Money sent to the old number reaches this account; moving it needs the PIN.
        from app.services import pin_service

        await pin_service.verify_pin(db, user.id, pin)
    if await _taken_by_other(db, user, target):
        raise ApiError(TAKEN)

    redis = get_redis()
    if await redis.exists(f"phoneotp-wait:{user.id}"):
        ttl = max(1, int(await redis.ttl(f"phoneotp-wait:{user.id}")))
        raise ApiError(f"Please wait {ttl} seconds before asking for another code", status_code=429)
    from app.sms import service as sms

    cfg = await sms.get_config()
    if await _count(f"phoneotp-sends:{user.id}", 3600) > int(cfg["maxPerUserPerHour"]):
        raise ApiError("Too many codes requested. Try again in an hour.", status_code=429)
    if await _count(f"phoneotp-number:{target}", 86400) > int(cfg["maxPerNumberPerDay"]):
        raise ApiError("Too many codes sent to this number today. Try again tomorrow.", status_code=429)

    code = f"{secrets.randbelow(1_000_000):06d}"
    body = (f"Your BukkaPay code is {code}. It expires in 10 minutes. "
            "Never share it: BukkaPay will never ask you for it.")
    settings = get_settings()
    if bulksms.is_configured():
        try:
            await sms.send(target, body, purpose="phone_verification", user_id=user.id, secret=True)
        except bulksms.SmsUnavailable as e:
            if e.reason == "paused":
                raise ApiError("Text messages are paused right now. Please try again later.", status_code=503) from e
            raise ApiError("We couldn't text the code just now. Please try again in a minute.",
                           status_code=503) from e
    elif settings.is_production:
        log.error("sms_not_configured", hint="set BULKSMS_TOKEN_ID and BULKSMS_TOKEN_SECRET")
        raise ApiError("Text messages are not available right now. Please try again later.", status_code=503)
    else:
        # Local development only: no SMS provider, so the code goes to the API log.
        log.warning("phone_code_dev", to=bulksms.mask(target), code=code)

    await redis.set(_key(user.id), json.dumps({"phone": target, "hash": _hash(user.id, target, code), "tries": 0}),
                    ex=CODE_TTL_SECONDS)
    await redis.set(f"phoneotp-wait:{user.id}", "1", ex=RESEND_SECONDS)
    return {"sentTo": bulksms.mask(target), "expiresIn": CODE_TTL_SECONDS, "resendIn": RESEND_SECONDS}


async def verify_code(db: AsyncSession, user: User, code: str) -> User:
    redis = get_redis()
    raw = await redis.get(_key(user.id))
    if not raw:
        raise ApiError("This code has expired. Ask for a new one.")
    pending = json.loads(raw)
    value = (code or "").strip()
    if not (value.isdigit() and len(value) == 6) or not hmac.compare_digest(
            pending["hash"], _hash(user.id, pending["phone"], value)):
        pending["tries"] = int(pending.get("tries", 0)) + 1
        left = MAX_ATTEMPTS - pending["tries"]
        if left <= 0:
            await redis.delete(_key(user.id))
            raise ApiError("Too many wrong codes. Ask for a new one.")
        ttl = await redis.ttl(_key(user.id))
        await redis.set(_key(user.id), json.dumps(pending), ex=max(1, int(ttl)))
        raise ApiError(f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.")

    phone = pending["phone"]
    if await _taken_by_other(db, user, phone):
        await redis.delete(_key(user.id))
        raise ApiError(TAKEN)
    old, old_verified = user.phone, user.phone_verified
    user.phone = phone
    user.phone_verified_at = datetime.now(UTC)
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise ApiError(TAKEN) from None
    await redis.delete(_key(user.id))
    log.info("phone_verified", user_id=str(user.id), changed=bool(old and old != phone))

    if old and old != phone and old_verified:
        await notify_old_number(old, user.id)
    return user


async def notify_old_number(old: str, user_id: uuid.UUID) -> None:
    """Tell the number that used to be on the account. Best effort: the change stands."""
    from app.sms import service as sms

    if not bulksms.is_configured():
        return
    try:
        await sms.send(old, "Your BukkaPay mobile number was just changed. If this wasn't you, "
                            "contact support@bukkapay.com now.", purpose="phone_changed", user_id=user_id)
    except bulksms.SmsUnavailable:
        pass
