"""Biometric sign-in with a device credential (see app.models.biometric).

enroll:  signed in + password (or transaction PIN for Google/Apple accounts) → a new device secret.
login:   device id + secret (released by the phone's Face ID / fingerprint) → a session and a rotated secret.
revoke:  by the customer (Security settings), on password reset, on account closure.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.redis import get_redis
from app.models.biometric import BiometricDevice
from app.models.user import User

MAX_DEVICES = 5
MAX_FAILURES = 5          # wrong secrets for one device before it is revoked
INVALID = "Biometric sign-in isn't set up on this device any more. Sign in with your password."


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _new_secret() -> str:
    return secrets.token_urlsafe(40)


async def enroll(db: AsyncSession, user: User, *, name: str, platform: str, password: str | None,
                 pin: str | None) -> tuple[BiometricDevice, str]:
    from app.core.security import verify_secret
    from app.services import pin_service

    if not user.verified:
        raise ApiError("Confirm your email first", status_code=403)
    if platform not in ("ios", "android"):
        raise ApiError("Biometric sign-in works in the BukkaPay iPhone and Android apps")
    if user.password:
        if not password or not verify_secret(password, user.password)[0]:
            raise ApiError("Your password is incorrect", status_code=403)
    elif user.transaction_pin:
        await pin_service.verify_pin(db, user.id, pin)
    else:
        raise ApiError("Set a transaction PIN first (Profile → Security)", status_code=403)
    live = (await db.execute(select(func.count(BiometricDevice.id)).where(
        BiometricDevice.user_id == user.id, BiometricDevice.revoked_at.is_(None)))).scalar_one()
    if live >= MAX_DEVICES:
        raise ApiError(f"You can use biometric sign-in on up to {MAX_DEVICES} devices. Remove one in Security settings.")
    secret = _new_secret()
    device = BiometricDevice(user_id=user.id, name=(name or "Phone").strip()[:60] or "Phone", platform=platform,
                             secret_hash=_hash(secret))
    db.add(device)
    user.biometric_enabled = True
    await db.flush()
    return device, secret


async def login(db: AsyncSession, *, device_id: str, secret: str) -> tuple[User, str, str]:
    """Returns (user, session token, rotated secret)."""
    from app.services import auth_service

    try:
        did = uuid.UUID(str(device_id))
    except ValueError:
        raise ApiError(INVALID, status_code=401) from None
    # Not locked yet: a wrong secret may revoke the device from another transaction.
    device = (await db.execute(select(BiometricDevice).where(BiometricDevice.id == did))).scalar_one_or_none()
    if device is None or device.revoked_at is not None:
        raise ApiError(INVALID, status_code=401)
    given = _hash(secret or "")
    current = hmac.compare_digest(given, device.secret_hash)
    previous = device.previous_hash is not None and hmac.compare_digest(given, device.previous_hash)
    if not (current or previous):
        # Counted outside the DB session: the refusal below rolls it back.
        redis = get_redis()
        fails = int(await redis.incr(f"bio_fail:{device.id}"))
        await redis.expire(f"bio_fail:{device.id}", 3600)
        if fails >= MAX_FAILURES:
            await _revoke_now(device.id, "too_many_failures")
        raise ApiError(INVALID, status_code=401)
    user = await db.get(User, device.user_id)
    if user is None or user.deleted_at is not None or user.frozen:
        raise ApiError("This account is restricted. Contact support.", status_code=403)
    if not user.verified:
        raise ApiError("Confirm your email first: sign in with your password.", status_code=403)
    await get_redis().delete(f"bio_fail:{device.id}")
    device = (await db.execute(select(BiometricDevice).where(BiometricDevice.id == did).with_for_update()
                               .execution_options(populate_existing=True))).scalar_one()
    if device.revoked_at is not None:
        raise ApiError(INVALID, status_code=401)
    fresh = _new_secret()
    # The secret just used becomes "previous" until the fresh one is used once.
    device.previous_hash = given if current else device.previous_hash
    device.secret_hash = _hash(fresh)
    device.last_used_at = datetime.now(UTC)
    token, _ = await auth_service.create_session_for_user(db, user.id)
    await db.flush()
    return user, token, fresh


async def _revoke_now(device_id, reason: str) -> None:
    from app.db.base import get_session_factory

    async with get_session_factory()() as s:
        await s.execute(update(BiometricDevice).where(BiometricDevice.id == device_id).values(
            revoked_at=datetime.now(UTC), revoked_reason=reason))
        await s.commit()


async def devices(db: AsyncSession, user_id) -> list[dict]:
    rows = (await db.execute(select(BiometricDevice).where(BiometricDevice.user_id == user_id,
                                                           BiometricDevice.revoked_at.is_(None))
                             .order_by(BiometricDevice.created_at.desc()))).scalars().all()
    return [{"id": str(d.id), "name": d.name, "platform": d.platform, "createdAt": d.created_at.isoformat(),
             "lastUsedAt": d.last_used_at.isoformat() if d.last_used_at else None} for d in rows]


async def revoke(db: AsyncSession, user: User, device_id: str) -> None:
    try:
        did = uuid.UUID(str(device_id))
    except ValueError:
        raise ApiError("Device not found", status_code=404) from None
    d = await db.get(BiometricDevice, did)
    if d is None or d.user_id != user.id or d.revoked_at is not None:
        raise ApiError("Device not found", status_code=404)
    d.revoked_at, d.revoked_reason = datetime.now(UTC), "removed_by_customer"
    await db.flush()
    await _sync_flag(db, user)


async def revoke_all(db: AsyncSession, user_id, reason: str) -> None:
    await db.execute(update(BiometricDevice).where(BiometricDevice.user_id == user_id,
                                                   BiometricDevice.revoked_at.is_(None))
                     .values(revoked_at=datetime.now(UTC), revoked_reason=reason[:40]))
    user = await db.get(User, user_id)
    if user is not None:
        user.biometric_enabled = False
    await db.flush()


async def _sync_flag(db: AsyncSession, user: User) -> None:
    live = (await db.execute(select(func.count(BiometricDevice.id)).where(
        BiometricDevice.user_id == user.id, BiometricDevice.revoked_at.is_(None)))).scalar_one()
    user.biometric_enabled = live > 0
    await db.flush()
