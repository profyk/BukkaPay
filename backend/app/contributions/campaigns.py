"""Contribution campaigns (crowdfunding for funerals, church, weddings, events, medical, school, community…).

A campaign is a ContributionGroup backed by a payment link, so it is paid through the same public pay page
(pay.bukkapay.com/<link id>) as any payment link:
  - BukkaPay users pay any amount from their wallet (in the app, with their PIN);
  - everyone else pays by card or bank where those rails are live — the same rails as top-ups.
Every contribution lands straight in the ORGANISER'S wallet in the campaign currency, less BukkaPay's
contribution fee (fee rule `contribution`, revenue SYS_REVENUE_CONTRIBUTIONS). Contributors always see
whose wallet the money lands in, whether that person is identity-verified, the fee, and when the campaign ends.
Admins see every campaign's totals and can suspend one (danger code + reason).
"""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import posting
from app.models.contribution import Contribution, ContributionGroup
from app.models.user import User

CAMPAIGN_TYPES = {
    "funeral": "Funeral", "church": "Church / religious", "wedding": "Wedding", "event": "Event",
    "medical": "Medical", "education": "School / education", "community": "Community", "emergency": "Emergency",
    "other": "Other",
}
LEGACY_CATEGORY = {"funeral": "emergency", "church": "community", "wedding": "event", "event": "event",
                   "medical": "medical", "education": "education", "community": "community",
                   "emergency": "emergency", "other": "other"}
MAX_DAYS = 180
MIN_CONTRIBUTION = Decimal("1.00")
# The link's ceiling: campaigns take any amount and may pass their target; this only stops absurd totals.
CEILING = Decimal("10000000.00")


def _now() -> datetime:
    return datetime.now(UTC)


async def create(db: AsyncSession, user: User, *, title: str, description: str | None, campaign_type: str,
                 currency: str, end_date: datetime, target: str | None = None, beneficiary_note: str | None = None,
                 show_total: bool = True) -> ContributionGroup:
    from app.features import service as features  # noqa: F401  (contributions are a core feature: no flag)
    from app.models.enums import (
        LinkType,
        PaymentLinkDestination,
        PaymentLinkStatus,
        PaymentLinkType,
    )
    from app.models.payment_link import PaymentLink
    from app.models.wallet import WalletCard

    if user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    if campaign_type not in CAMPAIGN_TYPES:
        raise ApiError("Choose what the campaign is for")
    name = (title or "").strip()
    if not 4 <= len(name) <= 100:
        raise ApiError("Give the campaign a title (4–100 characters)")
    currency = (currency or "").upper()
    wallet = (await db.execute(select(WalletCard).where(WalletCard.user_id == user.id, WalletCard.currency == currency,
                                                        WalletCard.wallet_type.in_(("core_usd", "local_sub")))
                               )).scalars().first()
    if wallet is None:
        raise ApiError(f"You need a {currency} wallet: contributions land there")
    end = end_date if end_date.tzinfo else end_date.replace(tzinfo=UTC)
    if end <= _now() + timedelta(hours=1) or end > _now() + timedelta(days=MAX_DAYS):
        raise ApiError(f"The end date must be between 1 hour and {MAX_DAYS} days from now")
    goal = posting.parse_amount(target, field="target") if target not in (None, "") else None

    link = PaymentLink(sender_id=user.id, amount=CEILING, currency=currency, description=name,
                       amount_paid=Decimal("0.00"), remaining_balance=CEILING, allow_partial_payment=True,
                       minimum_payment=MIN_CONTRIBUTION, type=PaymentLinkType.PERSONAL, region="local",
                       destination=PaymentLinkDestination.WALLET, link_type=LinkType.PAYMENT,
                       receive_currency=currency, status=PaymentLinkStatus.PENDING, expires_at=end)
    db.add(link)
    await db.flush()
    group = ContributionGroup(
        creator_id=user.id, title=name, description=(description or "").strip()[:4000] or None,
        category=LEGACY_CATEGORY[campaign_type], campaign_type=campaign_type, target_amount=goal,
        current_amount=Decimal("0.00"), currency=currency, share_code=secrets.token_urlsafe(6),
        paid_out_amount=Decimal("0.00"), is_active=True, end_date=end, payment_link_id=link.id,
        beneficiary_note=(beneficiary_note or "").strip()[:300] or None, show_total=show_total)
    db.add(group)
    await db.flush()
    return group


async def for_link(db: AsyncSession, link_id) -> ContributionGroup | None:
    return (await db.execute(select(ContributionGroup).where(ContributionGroup.payment_link_id == link_id))
            ).scalar_one_or_none()


async def record(db: AsyncSession, group: ContributionGroup, *, amount: Decimal, fee: Decimal, method: str,
                 payer_name: str | None, payer_user_id, reference: str | None) -> Contribution:
    """Called from the payment-link settlement, inside the same journal entry's transaction."""
    c = Contribution(group_id=group.id, contributor_id=payer_user_id,
                     contributor_name=(payer_name or "Supporter")[:120], amount=amount, is_anonymous=False,
                     status="paid", method=method, fee=fee, net=amount - fee, reference=reference)
    db.add(c)
    # current_amount is the old escrow balance (ledger-maintained); campaigns never hold money, so the
    # amount raised is the sum of paid contributions (raised()).
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, group.creator_id, NotificationType.SUCCESS, "New contribution",
        f"{c.contributor_name} gave {group.currency} {amount:.2f} to {group.title}. "
        f"{group.currency} {amount - fee:.2f} is in your wallet.", related_id=str(group.id), related_type="contribution")
    await db.flush()
    return c


async def raised(db: AsyncSession, group: ContributionGroup) -> tuple[int, Decimal]:
    n, total = (await db.execute(select(func.count(Contribution.id), func.coalesce(func.sum(Contribution.amount), 0))
                                 .where(Contribution.group_id == group.id, Contribution.status == "paid"))).one()
    return int(n), Decimal(total).quantize(Decimal("0.01"))


def is_open(group: ContributionGroup) -> bool:
    return bool(group.is_active and not group.suspended_at and (group.end_date is None or group.end_date > _now()))


async def public_view(db: AsyncSession, group: ContributionGroup) -> dict:
    """What anyone with the link sees. Always shows where the money lands."""
    from app.network import fees

    organiser = await db.get(User, group.creator_id)
    count, total = await raised(db, group)
    fee = await fees.compute(db, "contribution", Decimal("100.00"), currency=group.currency,
                             country=organiser.residence_country if organiser else None)
    recent = (await db.execute(select(Contribution).where(Contribution.group_id == group.id,
                                                          Contribution.status == "paid")
                               .order_by(Contribution.created_at.desc()).limit(10))).scalars().all()
    verified = bool(organiser and (organiser.kyc_level or 0) >= 2)
    org_name = organiser.kyc_full_name or organiser.name if organiser else "BukkaPay user"
    return {
        "id": str(group.id), "title": group.title, "description": group.description,
        "type": group.campaign_type or "other", "typeLabel": CAMPAIGN_TYPES.get(group.campaign_type or "other", "Other"),
        "beneficiaryNote": group.beneficiary_note, "currency": group.currency,
        "raised": str(total) if group.show_total else None,
        "target": str(group.target_amount) if group.target_amount is not None else None,
        "contributors": count, "endsAt": group.end_date.isoformat() if group.end_date else None,
        "open": is_open(group), "suspended": bool(group.suspended_at),
        "organiser": {"name": org_name, "verified": verified},
        "destination": f"Paid straight into {org_name}'s BukkaPay wallet ({group.currency})"
                       + (" — identity verified by BukkaPay" if verified else " — identity not yet verified"),
        "feePercent": str(Decimal(fee.fee)),  # fee on 100 = percent (plus any fixed part)
        "minimum": str(MIN_CONTRIBUTION),
        "recent": [{"name": "Anonymous" if c.is_anonymous else c.contributor_name.split(" ")[0],
                    "amount": str(c.amount) if group.show_total else None,
                    "at": c.created_at.isoformat()} for c in recent],
    }


async def close(db: AsyncSession, group: ContributionGroup, *, by: str, reason: str | None = None) -> None:
    from app.models.enums import PaymentLinkStatus
    from app.models.payment_link import PaymentLink

    group.is_active = False
    if group.payment_link_id:
        link = await db.get(PaymentLink, group.payment_link_id)
        if link is not None and link.status == PaymentLinkStatus.PENDING:
            link.status = PaymentLinkStatus.CANCELLED
    if by == "admin":
        group.suspended_at, group.suspended_reason = _now(), (reason or "")[:300] or None
    await db.flush()


async def admin_list(db: AsyncSession, *, status: str | None = None) -> list[dict]:
    stmt = select(ContributionGroup, User).join(User, User.id == ContributionGroup.creator_id).where(
        ContributionGroup.payment_link_id.is_not(None))
    now = _now()
    if status == "open":
        stmt = stmt.where(ContributionGroup.is_active.is_(True), ContributionGroup.end_date > now)
    elif status == "ended":
        stmt = stmt.where((ContributionGroup.is_active.is_(False)) | (ContributionGroup.end_date <= now))
    elif status == "suspended":
        stmt = stmt.where(ContributionGroup.suspended_at.is_not(None))
    rows = (await db.execute(stmt.order_by(ContributionGroup.created_at.desc()).limit(500))).all()
    ids = [g.id for g, _ in rows]
    sums = {}
    if ids:
        sums = {gid: (n, gross, fee) for gid, n, gross, fee in (await db.execute(
            select(Contribution.group_id, func.count(Contribution.id), func.coalesce(func.sum(Contribution.amount), 0),
                   func.coalesce(func.sum(Contribution.fee), 0))
            .where(Contribution.group_id.in_(ids), Contribution.status == "paid").group_by(Contribution.group_id))).all()}
    out = []
    for g, u in rows:
        n, gross, fee = sums.get(g.id, (0, Decimal(0), Decimal(0)))
        out.append({"id": str(g.id), "title": g.title, "type": g.campaign_type, "currency": g.currency,
                    "organiser": {"id": str(u.id), "name": u.name, "verified": (u.kyc_level or 0) >= 2},
                    "contributions": n, "collected": f"{gross:.2f}", "fees": f"{fee:.2f}", "toOrganiser": f"{gross - fee:.2f}",
                    "target": str(g.target_amount) if g.target_amount is not None else None,
                    "endsAt": g.end_date.isoformat() if g.end_date else None, "open": is_open(g),
                    "suspendedReason": g.suspended_reason, "linkId": str(g.payment_link_id),
                    "createdAt": g.created_at.isoformat() if g.created_at else None})
    return out


def new_id() -> uuid.UUID:
    return uuid.uuid4()
