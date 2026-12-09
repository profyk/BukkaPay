"""Transaction PIN — a 4-6 digit code the user sets from their profile and
must re-enter to authorize any payment or transfer, enforced server-side
(not just a client-side prompt a modified client could skip) on every
money-moving endpoint. Hashed with the same bcrypt path as the login
password (app.core.security), with failed-attempt lockout so a stolen
session token alone can't be used to brute-force it.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.redis import get_redis
from app.core.security import hash_secret, verify_secret
from app.models.user import User

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
PIN_PATTERN = re.compile(r"^\d{4,6}$")
FAIL_WINDOW_SECONDS = 60 * 60

# Failed tries and the lockout live in Redis, not only on the user row: a wrong
# PIN ends the request with an error, which rolls back the database session, so
# a counter kept only in the DB never grew and the lockout never started.


async def _lock_seconds_left(user: User) -> int:
    ttl = await get_redis().ttl(f"pin_lock:{user.id}")
    left = int(ttl) if ttl and int(ttl) > 0 else 0
    if user.pin_locked_until and user.pin_locked_until > datetime.now(UTC):
        left = max(left, int((user.pin_locked_until - datetime.now(UTC)).total_seconds()))
    return left


async def _raise_if_locked(user: User) -> None:
    left = await _lock_seconds_left(user)
    if left > 0:
        minutes_left = max(1, left // 60 + (1 if left % 60 else 0))
        raise ApiError(f"Too many incorrect PIN attempts. Try again in {minutes_left} minute(s).", status_code=423)


async def _record_failure(user: User, message: str) -> None:
    redis = get_redis()
    fails = int(await redis.incr(f"pin_fail:{user.id}"))
    if fails == 1:
        await redis.expire(f"pin_fail:{user.id}", FAIL_WINDOW_SECONDS)
    from app.security import service as security

    await security.record("pin_failed", severity="high" if fails >= MAX_FAILED_ATTEMPTS else "medium", user_id=user.id,
                          detail={"attempt": fails})
    if fails >= MAX_FAILED_ATTEMPTS:
        await redis.set(f"pin_lock:{user.id}", "1", ex=LOCKOUT_MINUTES * 60)
        await redis.delete(f"pin_fail:{user.id}")
        raise ApiError(f"Too many incorrect PIN attempts. Try again in {LOCKOUT_MINUTES} minutes.", status_code=423)
    remaining = MAX_FAILED_ATTEMPTS - fails
    raise ApiError(f"{message} {remaining} attempt(s) remaining.", status_code=401)


async def _clear_failures(user: User) -> None:
    await get_redis().delete(f"pin_fail:{user.id}")


def _validate_pin_format(pin: str) -> None:
    if not PIN_PATTERN.match(pin):
        raise ApiError("PIN must be 4 to 6 digits")


async def _get_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise ApiError("User not found", status_code=404)
    return user


async def get_status(db: AsyncSession, user_id: uuid.UUID) -> dict:
    user = await _get_user(db, user_id)
    left = await _lock_seconds_left(user)
    return {
        "has_pin": user.transaction_pin is not None,
        "locked": left > 0,
        "locked_until": datetime.now(UTC) + timedelta(seconds=left) if left > 0 else None,
    }


async def set_pin(db: AsyncSession, user_id: uuid.UUID, *, new_pin: str, current_pin: str | None) -> None:
    _validate_pin_format(new_pin)
    user = await _get_user(db, user_id)

    if user.transaction_pin is not None:
        if not current_pin:
            raise ApiError("Current PIN is required to change your PIN")
        await _raise_if_locked(user)
        valid, _ = verify_secret(current_pin, user.transaction_pin)
        if not valid:
            await _record_failure(user, "Current PIN is incorrect.")
        await _clear_failures(user)

    had_pin = user.transaction_pin is not None
    user.transaction_pin = hash_secret(new_pin)
    if had_pin:  # a new PIN turns biometric payments off everywhere (they were authorised with the old one)
        from app.services import biometric_pay

        await biometric_pay.revoke_all(db, user.id, "pin_changed")
    user.pin_failed_attempts = 0
    user.pin_locked_until = None
    await db.flush()


async def verify_pin(db: AsyncSession, user_id: uuid.UUID, pin: str | None, *, allow_biometric: bool = True) -> None:
    """Raises ApiError if the PIN is missing, wrong, not set, or the account
    is locked out from too many recent failures. Call this at the top of
    every payment/transfer service function, before any balance changes.

    `pin` may instead be a Face ID / fingerprint confirmation from the app
    (app.services.biometric_pay): it needs a PIN to be set, obeys the same
    lockout, and a wrong one counts as a wrong PIN."""
    user = await _get_user(db, user_id)

    if user.transaction_pin is None:
        raise ApiError("Set a transaction PIN in your profile before making payments", status_code=403)

    await _raise_if_locked(user)

    if not pin:
        raise ApiError("Transaction PIN is required", status_code=400)

    from app.services import biometric_pay

    if biometric_pay.is_assertion(pin):
        if not allow_biometric:
            raise ApiError("Enter your PIN for this", status_code=400)
        if not await biometric_pay.verify_assertion(db, user, pin):
            await _record_failure(user, "Biometric confirmation failed. Use your PIN.")
    else:
        valid, _ = verify_secret(pin, user.transaction_pin)
        if not valid:
            await _record_failure(user, "Incorrect PIN.")

    await _clear_failures(user)
    user.pin_failed_attempts = 0
    user.pin_locked_until = None
    await db.flush()
