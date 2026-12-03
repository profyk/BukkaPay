"""Changing the email address or mobile number on an account.

Customers (app):
- Email: prove it's you (password, or the transaction PIN for Google/Apple
  accounts without a password), then type the code Supabase emails to the
  NEW address. Only then does the address change; the old address is told.
- Mobile number: app.services.phone_verification (texted code; PIN when it
  replaces a verified number; the old number is told).

Admins (panel, danger code + reason, audited):
- Can set a new email or number for a customer who lost access, but the new
  one starts unconfirmed: the customer must confirm the email with a code at
  next sign-in, and the number with a texted code, before either counts.
  The old address/number is told.
- Can release a verified number (a recycled SIM) so its new owner can use it.
"""
from __future__ import annotations

import json
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.logging import log
from app.core.redis import get_redis
from app.models.user import User

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
CODE_TTL_SECONDS = 15 * 60
MAX_TRIES = 5


def _key(user_id: uuid.UUID) -> str:
    return f"emailchange:{user_id}"


async def _check_new_email(db: AsyncSession, user: User, email: str) -> str:
    from app.services import auth_service

    new = (email or "").strip().lower()
    if not EMAIL_RE.match(new) or len(new) > 254:
        raise ApiError("Enter a valid email address")
    if new == (user.email or "").lower():
        raise ApiError("That's already your email address")
    if await auth_service.is_admin_email(db, new):
        raise ApiError("This email belongs to a BukkaPay admin account and can't be used here.", status_code=403)
    taken = (await db.execute(select(User.id).where(func.lower(User.email) == new, User.id != user.id))).first()
    if taken is not None:
        raise ApiError("This email is already used by another BukkaPay account.")
    return new


async def _notify(old_email: str | None, user: User, *, what: str, new_value: str | None, by_admin: bool) -> None:
    from app.services import email_service

    if not old_email:
        return
    try:
        await email_service.send_contact_changed_email(old_email, name=user.name, what=what, new_value=new_value,
                                                      by_admin=by_admin)
    except Exception as e:  # the change stands; the notice is best effort
        log.warning("contact_change_notice_failed", user_id=str(user.id), error=type(e).__name__)


# ─── customer: email ────────────────────────────────────────────────────────


async def request_email_change(db: AsyncSession, user: User, *, new_email: str, password: str | None,
                               pin: str | None) -> dict:
    from app.core.security import verify_secret
    from app.integrations import supabase_auth
    from app.services import auth_service, pin_service

    if user.password:
        if not password or not verify_secret(password, user.password)[0]:
            raise ApiError("Your password is incorrect", status_code=403)
    elif user.transaction_pin:
        await pin_service.verify_pin(db, user.id, pin)
    new = await _check_new_email(db, user, new_email)
    try:
        await auth_service.send_email_code(new)
    except supabase_auth.SupabaseAuthUnavailable as e:
        raise ApiError("Email codes aren't available right now. Please try again later.", status_code=503) from e
    except ApiError:
        raise
    except Exception as e:
        log.error("email_change_code_failed", error=type(e).__name__)
        raise ApiError("We couldn't send the code just now. Please try again in a minute.", status_code=503) from e
    await get_redis().set(_key(user.id), json.dumps({"email": new, "tries": 0}), ex=CODE_TTL_SECONDS)
    return {"sentTo": new, "expiresIn": CODE_TTL_SECONDS}


async def confirm_email_change(db: AsyncSession, user: User, code: str) -> User:
    from sqlalchemy.exc import IntegrityError

    from app.integrations import supabase_auth

    redis = get_redis()
    raw = await redis.get(_key(user.id))
    if not raw:
        raise ApiError("This code has expired. Start the change again.")
    pending = json.loads(raw)
    value = (code or "").strip()
    ok = value.isdigit() and 6 <= len(value) <= 10 and await supabase_auth.verify_email_otp(pending["email"], value)
    if not ok:
        pending["tries"] = int(pending.get("tries", 0)) + 1
        left = MAX_TRIES - pending["tries"]
        if left <= 0:
            await redis.delete(_key(user.id))
            raise ApiError("Too many wrong codes. Start the change again.")
        await redis.set(_key(user.id), json.dumps(pending), ex=max(1, int(await redis.ttl(_key(user.id)))))
        raise ApiError(f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.")

    new = await _check_new_email(db, user, pending["email"])
    old = user.email
    user.email = new
    user.verified = True  # the code proved the new address
    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise ApiError("This email is already used by another BukkaPay account.") from None
    await redis.delete(_key(user.id))
    log.info("email_changed", user_id=str(user.id), by="customer")
    await _notify(old, user, what="email address", new_value=new, by_admin=False)
    return user


# ─── admin ──────────────────────────────────────────────────────────────────


async def admin_change_contact(db: AsyncSession, user: User, *, email: str | None = None,
                               phone: str | None = None) -> dict:
    """Returns what changed. New values start unconfirmed (see module doc)."""
    from app.services import phone_verification

    changed: dict = {}
    old_email = user.email
    if email is not None and email.strip() and email.strip().lower() != (user.email or "").lower():
        user.email = await _check_new_email(db, user, email)
        user.verified = False  # confirmed with a code at the customer's next sign-in
        changed["email"] = {"from": old_email, "to": user.email}
    old_phone, old_phone_verified = user.phone, user.phone_verified
    if phone is not None and phone.strip():
        new_phone = await phone_verification.normalize(db, user, phone)
        if new_phone != user.phone:
            if await phone_verification._taken_by_other(db, user, new_phone):
                raise ApiError(phone_verification.TAKEN)
            user.phone = new_phone
            user.phone_verified_at = None  # the customer confirms it with a texted code
            changed["phone"] = {"from": old_phone, "to": new_phone}
    if not changed:
        raise ApiError("Nothing to change: enter a different email address or mobile number")
    await db.flush()
    # Pending self-service changes are void; the customer can ask for a code for the new number at once.
    await get_redis().delete(_key(user.id), f"phoneotp:{user.id}", f"phoneotp-wait:{user.id}")

    if "email" in changed:
        await _notify(old_email, user, what="email address", new_value=user.email, by_admin=True)
    if "phone" in changed:
        await _notify(user.email, user, what="mobile number", new_value=user.phone, by_admin=True)
        if old_phone and old_phone_verified:
            await phone_verification.notify_old_number(old_phone, user.id)
    return changed


async def admin_release_phone(db: AsyncSession, user: User) -> None:
    """The number stays on the account but stops counting as verified, so whoever
    holds the SIM now can verify it on their own account."""
    if not user.phone_verified:
        raise ApiError("This account's number isn't verified, so there is nothing to release")
    user.phone_verified_at = None
    await db.flush()
