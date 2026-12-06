"""Confirm payments with Face ID / fingerprint instead of typing the PIN.

    enroll     PIN required → a random key for this phone (returned once; the server keeps it encrypted)
    challenge  for each payment: a random, single-use challenge, valid 2 minutes, bound to the user and key
    assertion  the phone's biometrics release the key from its keychain; it answers HMAC-SHA256(key, challenge)
               in the payment's ordinary `pin` field as  bio1.<key id>.<challenge>.<hex signature>
               (pin_service.verify_pin checks it, so every endpoint that takes a PIN takes this too)

The PIN stays the master: a wrong answer counts towards the same PIN lockout, a locked account refuses
biometrics too, and changing the PIN, resetting the password or closing the account revokes every key.
Too many wrong answers for one key revoke that key. Web browsers have no device biometrics: PIN only there.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.core.errors import ApiError
from app.core.redis import get_redis
from app.models.biometric import BiometricPaymentKey
from app.models.user import User

PREFIX = "bio1."
MAX_KEYS = 5
CHALLENGE_TTL = 120
MAX_KEY_FAILURES = 5


def is_assertion(pin: str | None) -> bool:
    return bool(pin) and pin.startswith(PREFIX)  # type: ignore[union-attr]


def sign(secret: str, challenge: str) -> str:
    """What the phone computes (also used by tests)."""
    return hmac.new(secret.encode(), challenge.encode(), hashlib.sha256).hexdigest()


async def enroll(db: AsyncSession, user: User, *, pin: str | None, name: str, platform: str
                 ) -> tuple[BiometricPaymentKey, str]:
    from app.services import pin_service

    if platform not in ("ios", "android"):
        raise ApiError("Face ID / fingerprint payments work in the BukkaPay iPhone and Android apps")
    await pin_service.verify_pin(db, user.id, pin, allow_biometric=False)  # turning it on needs the real PIN
    live = (await db.execute(select(func.count()).select_from(BiometricPaymentKey).where(
        BiometricPaymentKey.user_id == user.id, BiometricPaymentKey.revoked_at.is_(None)))).scalar_one()
    if live >= MAX_KEYS:
        raise ApiError(f"Biometric payments can be on for up to {MAX_KEYS} phones. Turn one off in Security settings.")
    secret = secrets.token_urlsafe(32)
    key = BiometricPaymentKey(user_id=user.id, name=(name or "Phone").strip()[:60] or "Phone", platform=platform,
                              secret_enc=crypto.encrypt(secret))
    db.add(key)
    await db.flush()
    return key, secret


async def _active_key(db: AsyncSession, user_id: uuid.UUID, key_id: str) -> BiometricPaymentKey | None:
    try:
        kid = uuid.UUID(key_id)
    except (ValueError, TypeError):
        return None
    key = await db.get(BiometricPaymentKey, kid)
    if key is None or key.user_id != user_id or key.revoked_at is not None:
        return None
    return key


async def challenge(db: AsyncSession, user_id: uuid.UUID, key_id: str) -> dict:
    key = await _active_key(db, user_id, key_id)
    if key is None:
        raise ApiError("Biometric payments are off for this phone. Use your PIN.", status_code=404)
    nonce = secrets.token_urlsafe(24).replace(".", "")
    await get_redis().set(f"biopay:{nonce}", f"{user_id}:{key.id}", ex=CHALLENGE_TTL)
    return {"challenge": nonce, "expiresIn": CHALLENGE_TTL}


async def verify_assertion(db: AsyncSession, user: User, assertion: str) -> bool:
    """True when `assertion` answers an unused challenge issued to this user for one of their live keys."""
    parts = assertion[len(PREFIX):].split(".")
    if len(parts) != 3:
        return False
    key_id, nonce, signature = parts
    redis = get_redis()
    issued = await redis.get(f"biopay:{nonce}")
    await redis.delete(f"biopay:{nonce}")  # single use, whatever the outcome
    if isinstance(issued, bytes):
        issued = issued.decode()
    key = await _active_key(db, user.id, key_id)
    if key is None or issued != f"{user.id}:{key.id}":
        return False
    secret = crypto.decrypt(key.secret_enc) or ""
    if not hmac.compare_digest(sign(secret, nonce), signature.lower()):
        fails = int(await redis.incr(f"biopay_fail:{key.id}"))
        await redis.expire(f"biopay_fail:{key.id}", 24 * 3600)
        if fails >= MAX_KEY_FAILURES:
            await _revoke_now(key.id, "too_many_failures")
        return False
    await redis.delete(f"biopay_fail:{key.id}")
    key.last_used_at = datetime.now(UTC)
    return True


async def _revoke_now(key_id: uuid.UUID, reason: str) -> None:
    """In its own transaction: the failed payment's rollback must not undo the revocation."""
    from app.db.base import get_session_factory

    async with get_session_factory()() as s:
        await s.execute(update(BiometricPaymentKey).where(BiometricPaymentKey.id == key_id,
                                                          BiometricPaymentKey.revoked_at.is_(None))
                        .values(revoked_at=datetime.now(UTC), revoked_reason=reason))
        await s.commit()


async def keys(db: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    rows = (await db.execute(select(BiometricPaymentKey).where(
        BiometricPaymentKey.user_id == user_id, BiometricPaymentKey.revoked_at.is_(None))
        .order_by(BiometricPaymentKey.created_at.desc()))).scalars().all()
    return [{"id": str(k.id), "name": k.name, "platform": k.platform, "createdAt": k.created_at.isoformat(),
             "lastUsedAt": k.last_used_at.isoformat() if k.last_used_at else None} for k in rows]


async def revoke(db: AsyncSession, user_id: uuid.UUID, key_id: str) -> None:
    key = await _active_key(db, user_id, key_id)
    if key is None:
        raise ApiError("Not found", status_code=404)
    key.revoked_at, key.revoked_reason = datetime.now(UTC), "removed_by_customer"
    await db.flush()


async def revoke_all(db: AsyncSession, user_id: uuid.UUID, reason: str) -> None:
    await db.execute(update(BiometricPaymentKey).where(BiometricPaymentKey.user_id == user_id,
                                                       BiometricPaymentKey.revoked_at.is_(None))
                     .values(revoked_at=datetime.now(UTC), revoked_reason=reason[:40]))
