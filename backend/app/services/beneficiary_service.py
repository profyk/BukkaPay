"""Beneficiaries: the people a customer pays, saved for one-tap sending.

A beneficiary is always a real BukkaPay user, found by @username, wallet ID or
mobile number when it is added (the customer sees their name before saving).
It is stored in the `contacts` table with `recipient_user_id` set; sending
always goes to that user's wallet ID, never to the text that was typed, so a
later change of username or number can't redirect money.
"""
import random
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.misc import Contact
from app.models.user import User
from app.services import wallet_service

MAX_BENEFICIARIES = 200
COLORS = ["#8B5CF6", "#EC4899", "#10B981", "#F59E0B", "#3B82F6", "#EF4444", "#14B8A6", "#6366F1"]


def mask_phone(phone: str | None) -> str | None:
    if not phone or len(phone) < 6:
        return None
    return f"{phone[:4]} ••• {phone[-3:]}"


def present(contact: Contact, user: User | None) -> dict:
    return {
        "id": contact.id,
        "nickname": contact.name,
        "name": user.name if user else contact.name,
        "username": user.username if user else contact.username.lstrip("@"),
        "walletId": user.wallet_id if user else None,
        "avatar": user.avatar if user else None,
        "verified": bool(user and user.kyc_level >= 2),
        "maskedPhone": mask_phone(user.phone) if user else None,
        "color": contact.color,
        "isFavorite": contact.is_favorite,
        "lastPaidAt": contact.last_paid_at,
        "available": bool(user and not user.frozen and user.deleted_at is None),
        "createdAt": contact.created_at,
    }


async def _owned(db: AsyncSession, user_id: uuid.UUID, beneficiary_id: str) -> Contact:
    try:
        bid = uuid.UUID(str(beneficiary_id))
    except ValueError:
        raise ApiError("Beneficiary not found", status_code=404) from None
    contact = (await db.execute(select(Contact).where(Contact.id == bid, Contact.user_id == user_id))).scalar_one_or_none()
    if contact is None:
        raise ApiError("Beneficiary not found", status_code=404)
    return contact


async def _link_legacy(db: AsyncSession, user_id: uuid.UUID, contacts: list[Contact], country: str | None) -> None:
    """Older contacts were free text; link the ones that name a real user."""
    for c in contacts:
        if c.recipient_user_id is None and c.username:
            try:
                found = await wallet_service.lookup_recipient(db, c.username, country=country)
            except ApiError:
                found = None
            if found is not None and found.id != user_id:
                c.recipient_user_id = found.id


async def list_beneficiaries(db: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    me = await db.get(User, user_id)
    contacts = list((await db.execute(select(Contact).where(Contact.user_id == user_id))).scalars().all())
    await _link_legacy(db, user_id, contacts, me.residence_country if me else None)
    await db.flush()
    ids = {c.recipient_user_id for c in contacts if c.recipient_user_id}
    users = {u.id: u for u in (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()} if ids else {}
    seen: set[uuid.UUID] = set()
    out = []
    for c in contacts:
        if c.recipient_user_id is None:
            continue  # free text that matches nobody can't be paid
        if c.recipient_user_id in seen:
            continue
        seen.add(c.recipient_user_id)
        out.append(present(c, users.get(c.recipient_user_id)))
    out.sort(key=lambda b: (not b["isFavorite"], -(b["lastPaidAt"].timestamp() if b["lastPaidAt"] else 0),
                            (b["nickname"] or b["name"] or "").lower()))
    return out


async def add_beneficiary(db: AsyncSession, user_id: uuid.UUID, *, identifier: str, nickname: str | None = None,
                          is_favorite: bool | None = None) -> tuple[dict, bool]:
    """Returns (beneficiary, created). Adding someone already saved returns the saved one."""
    me = await db.get(User, user_id)
    ident = (identifier or "").strip()
    if not ident:
        raise ApiError("Enter their @username, mobile number or wallet ID")
    recipient = await wallet_service.lookup_recipient(db, ident, country=me.residence_country if me else None)
    if recipient is None:
        what = "mobile number" if wallet_service.looks_like_phone(ident) else "@username or wallet ID"
        raise ApiError(f"No BukkaPay user found for this {what}", status_code=404)
    if recipient.id == user_id:
        raise ApiError("You can't add yourself as a beneficiary")
    if recipient.frozen:
        raise ApiError("This account can't receive money right now")

    existing = (await db.execute(select(Contact).where(
        Contact.user_id == user_id, Contact.recipient_user_id == recipient.id))).scalars().first()
    nick = (nickname or "").strip()[:60] or None
    if existing is not None:
        if nick:
            existing.name = nick
        if is_favorite is not None:
            existing.is_favorite = is_favorite
        await db.flush()
        return present(existing, recipient), False

    count = len((await db.execute(select(Contact.id).where(Contact.user_id == user_id))).all())
    if count >= MAX_BENEFICIARIES:
        raise ApiError(f"You can save up to {MAX_BENEFICIARIES} beneficiaries. Remove one to add another.")
    contact = Contact(user_id=user_id, recipient_user_id=recipient.id, name=nick or recipient.name,
                      username=recipient.username, color=random.choice(COLORS), is_favorite=bool(is_favorite))
    db.add(contact)
    await db.flush()
    return present(contact, recipient), True


async def update_beneficiary(db: AsyncSession, user_id: uuid.UUID, beneficiary_id: str, *,
                             nickname: str | None = None, is_favorite: bool | None = None) -> dict:
    contact = await _owned(db, user_id, beneficiary_id)
    if nickname is not None:
        nick = nickname.strip()[:60]
        if not nick:
            raise ApiError("Enter a name for this beneficiary")
        contact.name = nick
    if is_favorite is not None:
        contact.is_favorite = is_favorite
    await db.flush()
    recipient = await db.get(User, contact.recipient_user_id) if contact.recipient_user_id else None
    return present(contact, recipient)


async def remove_beneficiary(db: AsyncSession, user_id: uuid.UUID, beneficiary_id: str) -> None:
    contact = await _owned(db, user_id, beneficiary_id)
    # Remove duplicates of the same person too, so they don't reappear.
    if contact.recipient_user_id is not None:
        for dup in (await db.execute(select(Contact).where(
                Contact.user_id == user_id, Contact.recipient_user_id == contact.recipient_user_id))).scalars().all():
            await db.delete(dup)
    else:
        await db.delete(contact)
    await db.flush()
