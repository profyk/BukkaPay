"""Merchant staff email invites — like admin invites.

    invite   owner / administrator enters name, email, role → a one-time link (7 days; only its SHA-256 is stored) is
             emailed with "Accept and set your password"; the link is also returned so it can be shared another way
    accept   new to BukkaPay → choose a password (and accept the terms): a Business account is created, already email-
             verified (the link proves the address), and joins the business
             existing Business account with that email → its password, then it joins
             the email belongs to a personal account → refused with a clear message (staff need a Business account)
    resend   a new link (the old one stops working); cancel removes the invite
The older invite-code flow (/merchants/staff/link) keeps working for codes already shared.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.models.enums import MerchantStaffRole, MerchantStaffStatus
from app.models.merchant import Merchant, MerchantStaff
from app.models.user import User

INVITE_DAYS = 7
EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ROLE_LABELS = {"admin": "Administrator", "manager": "Administrator", "finance": "Finance", "cashier": "Cashier",
               "viewer": "Viewer"}
ROLE_SUMMARY = {
    "admin": "manage the business: staff, products, links and settings",
    "manager": "manage the business: staff, products, links and settings",
    "finance": "see reports, handle refunds, settlements and payouts",
    "cashier": "take payments with QR codes and payment links",
    "viewer": "see the business's payments and reports (read-only)",
}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def link(token: str) -> str:
    return f"{get_settings().merchant_web_url.rstrip('/')}/invite?token={token}"


def status_of(s: MerchantStaff) -> str:
    if s.status == MerchantStaffStatus.ACTIVE:
        return "active"
    if s.status == MerchantStaffStatus.REMOVED:
        return "removed"
    if s.invite_expires_at and s.invite_expires_at <= datetime.now(UTC):
        return "expired"
    return "pending"


async def _send_email(staff: MerchantStaff, merchant: Merchant, url: str, inviter: str | None) -> bool:
    if not get_settings().resend_api_key or not staff.email:
        return False
    from app.integrations import email_brand as eb
    from app.integrations.resend_client import send_resend_email

    role = str(staff.role.value if hasattr(staff.role, "value") else staff.role)
    label, summary = ROLE_LABELS.get(role, role.title()), ROLE_SUMMARY.get(role, "")
    business = merchant.business_name
    title = f"Join {business} on BukkaPay"
    content = (
        eb.heading(title)
        + eb.paragraph(f"Hello {eb.esc(staff.name)},")
        + eb.paragraph(f"{eb.esc(inviter or business)} has invited you to join <strong>{eb.esc(business)}</strong> "
                       f"on BukkaPay as <strong>{eb.esc(label)}</strong>"
                       + (f" &mdash; you'll be able to {eb.esc(summary)}." if summary else "."))
        + eb.paragraph("New to BukkaPay? You'll choose a password and you're in. Already have a BukkaPay Business "
                       "account with this email? Just enter its password.")
        + eb.button("Accept and set your password", url)
        + eb.note(f"This link works once and expires in {INVITE_DAYS} days. If you weren't expecting it, ignore "
                  "this email &mdash; nothing happens until the link is used. BukkaPay will never ask for your "
                  "password or PIN by email or phone.")
    )
    try:
        await send_resend_email(
            to=staff.email, subject=title, html=eb.layout(content, preheader=title),
            text=(f"Hello {staff.name},\n\n{inviter or business} has invited you to join {business} on BukkaPay as "
                  f"{label}.\n\nAccept and set your password: {url}\n\nThis link works once and expires in "
                  f"{INVITE_DAYS} days."))
    except Exception as e:  # noqa: BLE001 — the inviter still gets the link to share
        log.warning("staff_invite_email_failed", error=str(e)[:200])
        return False
    return True


def _issue(staff: MerchantStaff) -> str:
    token = secrets.token_urlsafe(32)
    staff.invite_token_hash = _hash(token)
    staff.invite_expires_at = datetime.now(UTC) + timedelta(days=INVITE_DAYS)
    staff.invite_sent_at = datetime.now(UTC)
    staff.invite_send_count = (staff.invite_send_count or 0) + 1
    return token


async def create(db: AsyncSession, merchant: Merchant, *, name: str, email: str, role: str,
                 inviter: User) -> tuple[MerchantStaff, str, bool]:
    from app.services import merchant_service

    name, email = (name or "").strip()[:120], (email or "").strip().lower()
    if not name:
        raise ApiError("Enter their name")
    if not EMAIL_RX.match(email) or len(email) > 254:
        raise ApiError("Enter a valid email address")
    if role not in MerchantStaffRole.__members__.values():
        raise ApiError(f"Unsupported role: {role}")
    owner = await db.get(User, merchant.user_id)
    if owner is not None and owner.email == email:
        raise ApiError("That's the owner's email — the owner already has full access")
    rows = (await db.execute(select(MerchantStaff).where(MerchantStaff.merchant_id == merchant.id,
                                                         func.lower(MerchantStaff.email) == email)
                             .with_for_update())).scalars().all()
    if any(s.status == MerchantStaffStatus.ACTIVE for s in rows):
        raise ApiError("This person already has access to the business", status_code=409)
    existing_user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing_user is not None and await merchant_service.get_staff_membership(db, merchant.id, existing_user.id):
        raise ApiError("This person already has access to the business", status_code=409)
    pending = next((s for s in rows if s.status == MerchantStaffStatus.PENDING), None)
    if pending is not None:  # inviting again = a fresh link for the same invite
        pending.name, pending.role = name, MerchantStaffRole(role)
        staff = pending
    else:
        staff = await merchant_service.invite_staff(db, merchant.id, name=name, role=role)
        staff.email = email
    staff.invited_by = inviter.id
    token = _issue(staff)
    await db.flush()
    sent = await _send_email(staff, merchant, link(token), inviter.name)
    return staff, token, sent


async def resend(db: AsyncSession, merchant: Merchant, staff: MerchantStaff, inviter: User) -> tuple[str, bool]:
    if staff.status != MerchantStaffStatus.PENDING:
        raise ApiError("Only a pending invite can be sent again", status_code=409)
    if not staff.email:
        raise ApiError("This invite has no email address — remove it and invite them by email")
    if staff.invite_sent_at and datetime.now(UTC) - staff.invite_sent_at < timedelta(minutes=1):
        raise ApiError("Please wait a minute before sending it again", status_code=429)
    token = _issue(staff)
    await db.flush()
    return token, await _send_email(staff, merchant, link(token), inviter.name)


async def for_token(db: AsyncSession, token: str, *, lock: bool = False) -> tuple[MerchantStaff, Merchant]:
    if not token or len(token) > 200:
        raise ApiError("This invite link isn't valid", status_code=404)
    stmt = select(MerchantStaff).where(MerchantStaff.invite_token_hash == _hash(token))
    if lock:
        stmt = stmt.with_for_update()
    staff = (await db.execute(stmt)).scalar_one_or_none()
    if staff is None:
        raise ApiError("This invite link isn't valid — it may have been replaced by a newer one. Ask for a new invite.",
                       status_code=404)
    merchant = await db.get(Merchant, staff.merchant_id)
    if merchant is None:
        raise ApiError("This business no longer exists", status_code=404)
    return staff, merchant


async def describe(db: AsyncSession, token: str) -> dict:
    staff, merchant = await for_token(db, token)
    user = (await db.execute(select(User).where(User.email == (staff.email or "")))).scalar_one_or_none()
    account = "none" if user is None else ("business" if user.account_type == "business" else "personal")
    role = str(staff.role.value if hasattr(staff.role, "value") else staff.role)
    return {"businessName": merchant.business_name, "logo": merchant.business_logo, "name": staff.name,
            "email": staff.email, "role": role, "roleLabel": ROLE_LABELS.get(role, role.title()),
            "roleSummary": ROLE_SUMMARY.get(role), "status": status_of(staff), "account": account,
            "expiresAt": staff.invite_expires_at.isoformat() if staff.invite_expires_at else None}


async def accept(db: AsyncSession, token: str, *, password: str, name: str | None,
                 accept_terms: bool) -> tuple[User, MerchantStaff, Merchant]:
    from app.core.security import verify_secret
    from app.services import auth_service

    staff, merchant = await for_token(db, token, lock=True)
    st = status_of(staff)
    if st == "active":
        raise ApiError("This invite has already been accepted — sign in at merchant.bukkapay.com", status_code=409)
    if st == "removed":
        raise ApiError("This invite was cancelled by the business", status_code=410)
    if st == "expired":
        raise ApiError("This invite has expired. Ask the business to send a new one.", status_code=410)
    email = (staff.email or "").lower()
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is not None:
        if user.account_type != "business":
            raise ApiError("This email belongs to a personal BukkaPay account. Staff need a BukkaPay Business account "
                           f"— ask {merchant.business_name} to invite a work email instead.", status_code=409)
        if not user.password:
            raise ApiError("This account signs in with Google or Apple. Set a password with Forgot password on the "
                           "sign-in page, then open this invite again.", status_code=409)
        valid, _ = verify_secret(password or "", user.password)
        if not valid:
            raise ApiError("That isn't the password for this BukkaPay account. Use Forgot password on the sign-in "
                           "page if you need to reset it.", status_code=401)
        if user.frozen:
            raise ApiError("This account is restricted. Contact BukkaPay support.", status_code=403)
    else:
        if len(password or "") < 10:
            raise ApiError("Choose a password of at least 10 characters")
        user = await auth_service.signup(
            db, name=(name or staff.name).strip()[:120] or staff.name, email=email,
            username=await _free_username(db, email), password=password, phone=None, country_code=None,
            residence_country=merchant.country_code, accept_terms=accept_terms, app="merchant", send_code=False)
        user.verified = True  # the invite link was delivered to this address
    from app.services import merchant_service

    if await merchant_service.get_staff_membership(db, merchant.id, user.id):
        raise ApiError("You already have access to this business", status_code=409)
    staff.user_id, staff.status, staff.linked_at = user.id, MerchantStaffStatus.ACTIVE, datetime.now(UTC)
    staff.invite_token_hash, staff.invite_expires_at = None, None  # the link works once
    await db.flush()
    await _notify_owner(db, merchant, staff)
    return user, staff, merchant


async def _free_username(db: AsyncSession, email: str) -> str:
    base = re.sub(r"[^a-z0-9_]", "", email.split("@")[0].lower())[:20] or "staff"
    for _ in range(20):
        candidate = f"{base}{secrets.randbelow(10000):04d}"
        if (await db.execute(select(User.id).where(User.username == candidate))).first() is None:
            return candidate
    return f"staff{secrets.token_hex(5)}"


async def _notify_owner(db: AsyncSession, merchant: Merchant, staff: MerchantStaff) -> None:
    from app.models.enums import NotificationType
    from app.services.notification_service import create_notification

    role = str(staff.role.value if hasattr(staff.role, "value") else staff.role)
    for uid in [u for u in {merchant.user_id, staff.invited_by} if u is not None]:
        await create_notification(db, uid, NotificationType.SUCCESS, f"{staff.name} joined {merchant.business_name}",
                                  f"They accepted your invite as {ROLE_LABELS.get(role, role)}.",
                                  related_id=str(merchant.id), related_type="merchant")
