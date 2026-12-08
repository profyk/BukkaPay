"""Changing the email address or mobile number on an account — the ONLY way it
can change (compliance + account-takeover protection).

Nobody changes a contact directly: not the customer's profile form, not an
admin. Every change is a ContactChangeRequest that completes only when, in one
step, the server verifies ALL of:

1. the customer typed the CURRENT value, and it matches the account exactly;
2. the code sent to the current contact ("it's really you") — or, when the
   current contact was never confirmed (or there is none), to the account's
   other confirmed contact;
3. the code sent to the NEW contact ("you own the new one");
4. the customer's password (or transaction PIN for Google/Apple accounts).

Phone codes are ours (6 digits, hashed); email codes are Supabase's (sent by
Resend). Codes last 15 minutes; 5 wrong submissions fail the request; a side
whose code was right stays right between tries (Supabase codes can't be
reused). Admins may OPEN a request on the customer's behalf (they must also
type the current value), resend codes or cancel — they never see a code and
cannot complete a request. Every request is kept as the audit trail.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.core.redis import get_redis
from app.integrations import bulksms
from app.models.contact_change import ContactChangeRequest
from app.models.user import User

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5
MAX_REQUESTS_PER_DAY = 5
MAX_RESENDS = 5
RESEND_SECONDS = 60
MAX_OLD_MISMATCHES = 5  # wrong "current value" typed, per hour

TAKEN_EMAIL = "This email is already used by another BukkaPay account."
TAKEN_PHONE = "This mobile number is already verified on another BukkaPay account."


# ─── helpers ────────────────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(req_id: uuid.UUID, side: str, code: str) -> str:
    secret = (get_settings().secret_key or "bukkapay-contact-change").encode()
    return hmac.new(secret, f"{req_id}:{side}:{code}".encode(), hashlib.sha256).hexdigest()


def mask_email(email: str | None) -> str:
    local, _, domain = (email or "").partition("@")
    return f"{local[:2]}•••@{domain}" if domain else "•••"


def mask(channel: str, value: str | None) -> str:
    return mask_email(value) if channel == "email" else bulksms.mask(value)


async def _normalize_email(value: str | None) -> str:
    v = (value or "").strip().lower()
    if not EMAIL_RE.match(v) or len(v) > 254:
        raise ApiError("Enter a valid email address")
    return v


async def _normalize_phone(db: AsyncSession, user: User, value: str | None) -> str:
    from app.services import phone_verification

    return await phone_verification.normalize(db, user, value or "")


async def _email_available(db: AsyncSession, user: User, email: str) -> None:
    from app.services import auth_service

    if await auth_service.is_admin_email(db, email):
        raise ApiError("This email belongs to a BukkaPay admin account and can't be used here.", status_code=403)
    if (await db.execute(select(User.id).where(func.lower(User.email) == email, User.id != user.id))).first():
        raise ApiError(TAKEN_EMAIL)


async def _phone_available(db: AsyncSession, user: User, phone: str) -> None:
    from app.services import phone_verification

    if await phone_verification._taken_by_other(db, user, phone):
        raise ApiError(TAKEN_PHONE)


def _old_side(user: User, kind: str) -> tuple[str, str]:
    """(channel, destination) for the "it's really you" code."""
    if kind == "email":
        if user.verified or not user.phone_verified:
            return "email", user.email
        return "phone", user.phone  # email never confirmed: prove it with the confirmed number
    if user.phone_verified:
        return "phone", user.phone
    return "email", user.email  # no confirmed number: prove it with the email


async def _send(req: ContactChangeRequest, side: str, channel: str, destination: str, user_id: uuid.UUID) -> None:
    """Send one side's code. Phone codes are generated here and stored hashed."""
    if channel == "email":
        from app.services import auth_service

        try:
            await auth_service.send_email_code(destination)
        except ApiError:
            raise
        except Exception as e:
            log.error("contact_change_email_code_failed", error=type(e).__name__)
            raise ApiError("We couldn't email the code just now. Please try again in a minute.", status_code=503) from e
        return
    from app.core import sandbox
    from app.sms import service as sms

    code = sandbox.CODE if sandbox.enabled() else f"{secrets.randbelow(1_000_000):06d}"
    what = "to confirm it's you" if side == "old" else "to confirm your new number"
    body = (f"BukkaPay code {code} {what}. It expires in 15 minutes. "
            "Never share it: BukkaPay staff will never ask for it.")
    if sandbox.enabled():
        pass  # sandbox: nothing is texted; the code is always sandbox.CODE
    elif not bulksms.is_configured() and not get_settings().is_production:
        log.warning("contact_change_code_dev", side=side, to=bulksms.mask(destination), code=code)
    else:
        try:
            await sms.send(destination, body, purpose="contact_change", user_id=user_id, secret=True)
        except bulksms.SmsUnavailable as e:
            raise ApiError("We couldn't text the code just now. Please try again in a minute.", status_code=503) from e
    if side == "old":
        req.old_code_hash = _hash(req.id, "old", code)
    else:
        req.new_code_hash = _hash(req.id, "new", code)


async def _persist(req_id: uuid.UUID, **values) -> None:
    """Write request state in its own transaction: it must stick even when the
    request that caused it ends in an error (which rolls the session back)."""
    from app.db.base import get_session_factory

    async with get_session_factory()() as db:
        await db.execute(update(ContactChangeRequest).where(ContactChangeRequest.id == req_id).values(**values))
        await db.commit()


def present(req: ContactChangeRequest, *, admin: bool = False) -> dict:
    expired = req.status == "pending" and req.expires_at <= _now()
    out = {
        "id": str(req.id), "kind": req.kind, "status": "expired" if expired else req.status,
        "oldChannel": req.old_channel, "oldDestination": mask(req.old_channel, req.old_destination),
        "newValue": req.new_value,
        "newDestination": mask(req.kind, req.new_value),
        "initiatedBy": req.initiated_by, "createdAt": req.created_at.isoformat() if req.created_at else None,
        "expiresAt": req.expires_at.isoformat(), "completedAt": req.completed_at.isoformat() if req.completed_at else None,
        "attemptsLeft": max(0, MAX_ATTEMPTS - (req.attempts or 0)),
    }
    if admin:
        out.update({
            "userId": str(req.user_id), "oldValue": req.old_value, "adminId": str(req.admin_id) if req.admin_id else None,
            "adminNote": req.admin_note, "ip": req.ip, "userAgent": req.user_agent, "failureReason": req.failure_reason,
            "cancelledAt": req.cancelled_at.isoformat() if req.cancelled_at else None, "cancelledBy": req.cancelled_by,
            "attempts": req.attempts,
        })
    return out


# ─── start ──────────────────────────────────────────────────────────────────


async def start(db: AsyncSession, user: User, *, kind: str, old_value: str | None, new_value: str,
                initiated_by: str = "customer", admin_id: uuid.UUID | None = None, admin_note: str | None = None,
                ip: str | None = None, user_agent: str | None = None) -> ContactChangeRequest:
    if kind not in ("email", "phone"):
        raise ApiError("Choose email or mobile number")
    if user.frozen or user.deleted_at is not None:
        raise ApiError("This account is restricted. Contact support.", status_code=403)
    redis = get_redis()

    # 1. The current value must be typed and must match the account exactly.
    mismatch_key = f"ccr-mismatch:{user.id}"
    if int(await redis.get(mismatch_key) or 0) >= MAX_OLD_MISMATCHES:
        raise ApiError("Too many attempts. Try again in an hour.", status_code=429)
    current = user.email if kind == "email" else user.phone
    typed = (old_value or "").strip()
    if current:
        try:
            typed_norm = await _normalize_email(typed) if kind == "email" else await _normalize_phone(db, user, typed)
        except ApiError:
            typed_norm = None
        if typed_norm != (current.lower() if kind == "email" else current):
            n = await redis.incr(mismatch_key)
            if n == 1:
                await redis.expire(mismatch_key, 3600)
            what = "email address" if kind == "email" else "mobile number"
            raise ApiError(f"The current {what} you entered doesn't match this account.")
    elif typed:
        raise ApiError("This account has no mobile number yet: leave the current number empty.")

    # 2. The new value: valid, different, free.
    if kind == "email":
        new = await _normalize_email(new_value)
        if current and new == current.lower():
            raise ApiError("The new email is the same as the current one")
        await _email_available(db, user, new)
    else:
        new = await _normalize_phone(db, user, new_value)
        if new == current:
            raise ApiError("The new number is the same as the current one")
        await _phone_available(db, user, new)

    # 3. Limits; one open request at a time.
    since = _now() - timedelta(days=1)
    recent = (await db.execute(select(func.count(ContactChangeRequest.id)).where(
        ContactChangeRequest.user_id == user.id, ContactChangeRequest.created_at >= since))).scalar_one()
    if recent >= MAX_REQUESTS_PER_DAY:
        raise ApiError("Too many change requests today. Try again tomorrow.", status_code=429)
    await db.execute(update(ContactChangeRequest).where(
        ContactChangeRequest.user_id == user.id, ContactChangeRequest.status == "pending",
    ).values(status="cancelled", cancelled_at=_now(), cancelled_by="system",
             failure_reason="Replaced by a newer request"))

    channel, destination = _old_side(user, kind)
    if not destination:
        raise ApiError("This account has no contact to confirm the change with. Contact support.")
    req = ContactChangeRequest(
        id=uuid.uuid4(), user_id=user.id, kind=kind, old_value=current, new_value=new, old_channel=channel,
        old_destination=destination, status="pending", attempts=0, initiated_by=initiated_by, admin_id=admin_id,
        admin_note=(admin_note or "").strip()[:500] or None, ip=(ip or "")[:64] or None,
        user_agent=(user_agent or "")[:500] or None, expires_at=_now() + TTL,
    )
    db.add(req)
    await db.flush()

    # 4. One code to the current contact, one to the new.
    await _send(req, "old", channel, destination, user.id)
    await _send(req, "new", kind, new, user.id)
    req.codes_sent_at = _now()
    await db.flush()
    await redis.set(f"ccr-wait:{req.id}:old", "1", ex=RESEND_SECONDS)
    await redis.set(f"ccr-wait:{req.id}:new", "1", ex=RESEND_SECONDS)
    log.info("contact_change_started", user_id=str(user.id), kind=kind, by=initiated_by, request_id=str(req.id))
    return req


# ─── look-ups, resend, cancel ───────────────────────────────────────────────


async def get_own(db: AsyncSession, user_id: uuid.UUID, request_id: str) -> ContactChangeRequest:
    try:
        rid = uuid.UUID(str(request_id))
    except ValueError:
        raise ApiError("Request not found", status_code=404) from None
    req = (await db.execute(select(ContactChangeRequest).where(
        ContactChangeRequest.id == rid, ContactChangeRequest.user_id == user_id))).scalar_one_or_none()
    if req is None:
        raise ApiError("Request not found", status_code=404)
    return req


async def pending_for(db: AsyncSession, user_id: uuid.UUID) -> ContactChangeRequest | None:
    return (await db.execute(select(ContactChangeRequest).where(
        ContactChangeRequest.user_id == user_id, ContactChangeRequest.status == "pending",
        ContactChangeRequest.expires_at > _now()).order_by(ContactChangeRequest.created_at.desc()))).scalars().first()


def _require_open(req: ContactChangeRequest) -> None:
    if req.status != "pending":
        raise ApiError(f"This request is {req.status}. Start a new one.")
    if req.expires_at <= _now():
        raise ApiError("This request has expired. Start a new one.")


async def resend(db: AsyncSession, req: ContactChangeRequest, side: str) -> dict:
    if side not in ("old", "new"):
        raise ApiError("Choose which code to resend")
    _require_open(req)
    redis = get_redis()
    if await redis.exists(f"ccr-wait:{req.id}:{side}"):
        ttl = max(1, int(await redis.ttl(f"ccr-wait:{req.id}:{side}")))
        raise ApiError(f"Please wait {ttl} seconds before asking for another code", status_code=429)
    n = await redis.incr(f"ccr-resends:{req.id}")
    if n == 1:
        await redis.expire(f"ccr-resends:{req.id}", int(TTL.total_seconds()))
    if n > MAX_RESENDS:
        raise ApiError("Too many codes sent for this request. Start a new one later.", status_code=429)
    if side == "old":
        await _send(req, "old", req.old_channel, req.old_destination, req.user_id)
    else:
        await _send(req, "new", req.kind, req.new_value, req.user_id)
    await db.flush()
    await redis.set(f"ccr-wait:{req.id}:{side}", "1", ex=RESEND_SECONDS)
    return {"sentTo": mask(req.old_channel, req.old_destination) if side == "old" else mask(req.kind, req.new_value)}


async def cancel(db: AsyncSession, req: ContactChangeRequest, *, by: str, reason: str | None = None) -> None:
    if req.status != "pending":
        raise ApiError(f"This request is already {req.status}")
    req.status, req.cancelled_at, req.cancelled_by = "cancelled", _now(), by
    req.failure_reason = (reason or "").strip()[:500] or None
    await db.flush()


# ─── complete ───────────────────────────────────────────────────────────────


async def _check_side(req: ContactChangeRequest, side: str, code: str) -> bool:
    redis = get_redis()
    ok_key = f"ccr-ok:{req.id}:{side}"
    if await redis.exists(ok_key):
        return True  # already proven in an earlier try
    value = (code or "").strip()
    if not (value.isdigit() and 6 <= len(value) <= 10):
        return False
    channel = req.old_channel if side == "old" else req.kind
    if channel == "phone":
        stored = req.old_code_hash if side == "old" else req.new_code_hash
        ok = bool(stored) and hmac.compare_digest(stored, _hash(req.id, side, value))
    else:
        from app.integrations import supabase_auth

        destination = req.old_destination if side == "old" else req.new_value
        ok = await supabase_auth.verify_email_otp(destination, value)
    if ok:
        await redis.set(ok_key, "1", ex=int(TTL.total_seconds()) + 60)
    return ok


async def complete(db: AsyncSession, user: User, req: ContactChangeRequest, *, old_code: str, new_code: str,
                   password: str | None, pin: str | None, keep_session: str | None = None) -> User:
    from app.core.security import verify_secret
    from app.services import pin_service, session_service

    _require_open(req)
    if user.frozen or user.deleted_at is not None:
        raise ApiError("This account is restricted. Contact support.", status_code=403)

    async def wrong(message: str) -> None:
        attempts = (req.attempts or 0) + 1
        if attempts >= MAX_ATTEMPTS:
            await _persist(req.id, attempts=attempts, status="failed", failure_reason="Too many wrong codes or passwords")
            raise ApiError("Too many wrong tries. This request is closed; start a new one.")
        await _persist(req.id, attempts=attempts)
        left = MAX_ATTEMPTS - attempts
        raise ApiError(f"{message} {left} {'try' if left == 1 else 'tries'} left.")

    # 4. Password, or the PIN for accounts without one (Google/Apple).
    if user.password:
        if not password or not verify_secret(password, user.password)[0]:
            await wrong("Your password is incorrect.")
    elif user.transaction_pin:
        await pin_service.verify_pin(db, user.id, pin)  # its own lockout
    else:
        raise ApiError("Set a transaction PIN first (Profile → Security), then finish the change.", status_code=403)

    # 2 + 3. Both codes.
    old_ok = await _check_side(req, "old", old_code)
    new_ok = await _check_side(req, "new", new_code)
    if not (old_ok and new_ok):
        where = []
        if not old_ok:
            where.append(f"sent to {mask(req.old_channel, req.old_destination)}")
        if not new_ok:
            where.append(f"sent to {mask(req.kind, req.new_value)}")
        await wrong(f"The code {' and the code '.join(where)} {'is' if len(where) == 1 else 'are'} not right.")

    # Nothing may have changed meanwhile.
    current = user.email if req.kind == "email" else user.phone
    if (current or None) != (req.old_value or None):
        await _persist(req.id, status="failed", failure_reason="The account's contact changed meanwhile")
        raise ApiError("Your details changed since this request was started. Start a new one.")
    if req.kind == "email":
        await _email_available(db, user, req.new_value)
    else:
        await _phone_available(db, user, req.new_value)

    old_email, old_phone, old_phone_verified = user.email, user.phone, user.phone_verified
    now = _now()
    if req.kind == "email":
        user.email = req.new_value
        user.verified = True  # proven by the code to the new address
    else:
        user.phone = req.new_value
        user.phone_verified_at = now  # proven by the code to the new number
    req.status, req.completed_at = "completed", now
    from sqlalchemy.exc import IntegrityError

    try:
        async with db.begin_nested():
            await db.flush()
    except IntegrityError:
        raise ApiError(TAKEN_EMAIL if req.kind == "email" else TAKEN_PHONE) from None

    # Everyone else signed in as this customer is signed out.
    from app.models.user import UserSession

    others = (await db.execute(select(UserSession.token).where(
        UserSession.user_id == user.id, UserSession.token != (keep_session or "")))).scalars().all()
    for token in others:
        await session_service.revoke_session(db, token)
    redis = get_redis()
    await redis.delete(f"ccr-ok:{req.id}:old", f"ccr-ok:{req.id}:new", f"phoneotp:{user.id}")
    log.info("contact_change_completed", user_id=str(user.id), kind=req.kind, request_id=str(req.id),
             by=req.initiated_by, sessions_revoked=len(others))

    await _tell(db, user, req, old_email=old_email, old_phone=old_phone, old_phone_verified=old_phone_verified)
    return user


async def _tell(db: AsyncSession, user: User, req: ContactChangeRequest, *, old_email: str, old_phone: str | None,
                old_phone_verified: bool) -> None:
    from app.models.enums import NotificationType
    from app.services import email_service, notification_service, phone_verification

    what = "email address" if req.kind == "email" else "mobile number"
    try:
        await email_service.send_contact_changed_email(old_email, name=user.name, what=what, new_value=req.new_value)
        if req.kind == "email":
            await email_service.send_contact_changed_email(req.new_value, name=user.name, what=what,
                                                          new_value=req.new_value)
    except Exception as e:
        log.warning("contact_change_notice_failed", error=type(e).__name__)
    if req.kind == "phone" and old_phone and old_phone_verified:
        await phone_verification.notify_old_number(old_phone, user.id)
    try:
        await notification_service.create_notification(
            db, user.id, NotificationType.ALERT, f"Your {what} was changed",
            f"Your {what} is now {mask(req.kind, req.new_value)}. If this wasn't you, contact support right away.")
    except Exception as e:
        log.warning("contact_change_inapp_notice_failed", error=type(e).__name__)


# ─── admin views ────────────────────────────────────────────────────────────


async def admin_release_phone(db: AsyncSession, user: User) -> None:
    """A recycled SIM: the number stays on the account (unchanged) but stops counting
    as verified, so nobody can pay this account by it and whoever holds the SIM now
    can prove it on their own account. Danger code + reason; the customer is told."""
    from app.models.enums import NotificationType
    from app.services import notification_service

    if not user.phone_verified:
        raise ApiError("This account's number isn't verified, so there is nothing to release")
    user.phone_verified_at = None
    await db.flush()
    await notification_service.create_notification(
        db, user.id, NotificationType.ALERT, "Your mobile number needs confirming again",
        "BukkaPay support marked your number as no longer confirmed (for example after a SIM change). "
        "Confirm it again in Profile, or change it there.")


async def list_requests(db: AsyncSession, *, user_id: str | None = None, status: str | None = None,
                        page: int = 1, limit: int = 50) -> dict:
    stmt = select(ContactChangeRequest, User).join(User, User.id == ContactChangeRequest.user_id)
    if user_id:
        try:
            stmt = stmt.where(ContactChangeRequest.user_id == uuid.UUID(user_id))
        except ValueError:
            raise ApiError("Invalid user") from None
    if status == "expired":
        stmt = stmt.where(ContactChangeRequest.status == "pending", ContactChangeRequest.expires_at <= _now())
    elif status == "pending":
        stmt = stmt.where(ContactChangeRequest.status == "pending", ContactChangeRequest.expires_at > _now())
    elif status:
        stmt = stmt.where(ContactChangeRequest.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(ContactChangeRequest.created_at.desc())
                             .offset((page - 1) * limit).limit(limit))).all()
    return {
        "items": [{**present(r, admin=True), "userName": u.name, "userEmail": u.email} for r, u in rows],
        "total": total, "page": page, "pages": max(1, -(-total // limit)),
    }
