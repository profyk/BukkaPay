import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment_link import PaymentLink
from app.models.user import User
from app.models.wallet import InternationalTransfer, Transaction, WalletCard


async def list_transactions(
    db: AsyncSession, *, page: int, limit: int, user_id: str | None,
) -> tuple[list[tuple[Transaction, User]], int]:
    stmt = (
        select(Transaction, User).join(User, Transaction.user_id == User.id)
        .where(Transaction.deleted_at.is_(None))
    )
    count_stmt = select(func.count()).select_from(Transaction).where(Transaction.deleted_at.is_(None))
    if user_id:
        try:
            parsed_user_id = uuid.UUID(user_id)
            stmt = stmt.where(Transaction.user_id == parsed_user_id)
            count_stmt = count_stmt.where(Transaction.user_id == parsed_user_id)
        except ValueError:
            pass
    stmt = stmt.order_by(Transaction.created_at.desc()).limit(limit).offset((page - 1) * limit)
    rows = (await db.execute(stmt)).all()

    total = (await db.execute(count_stmt)).scalar_one()
    return rows, total


async def flag_transaction(transaction_id: str) -> dict:
    # No-op that acknowledges the flag intent, matching the Node handler
    # exactly (there is no status column on transactions to persist this).
    return {"success": True, "id": transaction_id, "flagged": True}


async def delete_transaction(db: AsyncSession, transaction_id: str) -> None:
    """Soft-delete: a financial ledger should stay append-only, so this
    hides the row from normal views instead of destroying it outright."""
    try:
        transaction_uuid = uuid.UUID(transaction_id)
    except ValueError:
        return
    result = await db.execute(select(Transaction).where(Transaction.id == transaction_uuid))
    transaction = result.scalar_one_or_none()
    if transaction is not None:
        from datetime import UTC, datetime
        transaction.deleted_at = datetime.now(UTC)
        await db.flush()


WALLET_SORTS = {"newest": WalletCard.created_at.desc(), "oldest": WalletCard.created_at.asc(),
                "balance_desc": WalletCard.balance.desc(), "balance_asc": WalletCard.balance.asc()}


async def list_wallets(
    db: AsyncSession, *, page: int, limit: int, user_id: str | None, search: str | None = None,
    wallet_type: str | None = None, currency: str | None = None, status: str | None = None,
    sort: str = "newest",
) -> tuple[list[tuple[WalletCard, User]], int]:
    """Wallets with their owners; every filter also applies to the total (pagination stays right)."""
    conds = []
    if user_id:
        try:
            conds.append(WalletCard.user_id == uuid.UUID(user_id))
        except ValueError:
            conds.append(WalletCard.id.is_(None))
    if search:
        term = search.strip()
        like = f"%{term.replace('%', '').replace('_', '')}%"
        ors = [User.email.ilike(like), User.name.ilike(like)]
        try:
            ors.append(WalletCard.id == uuid.UUID(term))
        except ValueError:
            pass
        conds.append(or_(*ors))
    if wallet_type in ("core_usd", "local_sub", "extra"):
        conds.append(WalletCard.wallet_type == wallet_type)
    if currency:
        conds.append(WalletCard.currency == currency.upper()[:3])
    if status == "active":
        conds += [WalletCard.frozen.is_(False), WalletCard.blocked.is_(False)]
    elif status == "frozen":
        conds += [WalletCard.frozen.is_(True), WalletCard.blocked.is_(False)]
    elif status == "blocked":
        conds.append(WalletCard.blocked.is_(True))
    elif status == "flagged":
        conds.append(WalletCard.flagged.is_(True))
    elif status == "funded":
        conds.append(WalletCard.balance > 0)
    base = select(WalletCard, User).join(User, WalletCard.user_id == User.id).where(*conds)
    stmt = base.order_by(WALLET_SORTS.get(sort, WALLET_SORTS["newest"]), WalletCard.id) \
        .limit(limit).offset((page - 1) * limit)
    rows = (await db.execute(stmt)).all()
    total = (await db.execute(select(func.count()).select_from(WalletCard).join(User, WalletCard.user_id == User.id)
                              .where(*conds))).scalar_one()
    return rows, total


async def wallet_overview(db: AsyncSession) -> list[dict]:
    """Totals per wallet type and currency, with how many are frozen / blocked / flagged / funded."""
    from sqlalchemy import case

    rows = (await db.execute(
        select(WalletCard.wallet_type, WalletCard.currency, func.count(), func.coalesce(func.sum(WalletCard.balance), 0),
               func.sum(case((WalletCard.balance > 0, 1), else_=0)),
               func.sum(case((WalletCard.frozen.is_(True), 1), else_=0)),
               func.sum(case((WalletCard.blocked.is_(True), 1), else_=0)),
               func.sum(case((WalletCard.flagged.is_(True), 1), else_=0)))
        .group_by(WalletCard.wallet_type, WalletCard.currency)
        .order_by(WalletCard.wallet_type, WalletCard.currency)
    )).all()
    return [{"walletType": t, "currency": c, "count": n, "balance": f"{b:.2f}", "funded": int(f or 0),
             "frozen": int(fz or 0), "blocked": int(bl or 0), "flagged": int(fl or 0)}
            for t, c, n, b, f, fz, bl, fl in rows]


async def get_wallet_card(db: AsyncSession, card_id: str) -> WalletCard | None:
    try:
        card_uuid = uuid.UUID(card_id)
    except ValueError:
        return None
    result = await db.execute(select(WalletCard).where(WalletCard.id == card_uuid))
    return result.scalar_one_or_none()


async def set_card_frozen(card: WalletCard, frozen: bool) -> WalletCard:
    card.frozen = frozen
    return card


async def set_card_blocked(card: WalletCard, blocked: bool) -> WalletCard:
    card.blocked = blocked
    return card


async def set_card_flagged(card: WalletCard, flagged: bool) -> WalletCard:
    card.flagged = flagged
    return card


async def list_payment_links(
    db: AsyncSession, *, page: int, limit: int, status: str | None,
) -> tuple[list[tuple[PaymentLink, User]], int]:
    stmt = select(PaymentLink, User).join(User, PaymentLink.sender_id == User.id)
    if status:
        stmt = stmt.where(PaymentLink.status == status)
    stmt = stmt.order_by(PaymentLink.created_at.desc()).limit(limit).offset((page - 1) * limit)
    rows = (await db.execute(stmt)).all()

    total = (await db.execute(select(func.count()).select_from(PaymentLink))).scalar_one()
    return rows, total


async def get_payment_link(db: AsyncSession, link_id: str) -> PaymentLink | None:
    try:
        link_uuid = uuid.UUID(link_id)
    except ValueError:
        return None
    result = await db.execute(select(PaymentLink).where(PaymentLink.id == link_uuid))
    return result.scalar_one_or_none()


async def update_payment_link_status(link: PaymentLink, status: str) -> PaymentLink:
    link.status = status
    return link


async def delete_payment_link(db: AsyncSession, link: PaymentLink) -> None:
    await db.delete(link)
    await db.flush()


async def list_international_transfers(
    db: AsyncSession, *, page: int, limit: int, user_id: str | None,
) -> tuple[list[InternationalTransfer], dict[uuid.UUID, User], int]:
    stmt = select(InternationalTransfer)
    if user_id:
        try:
            user_uuid = uuid.UUID(user_id)
            stmt = stmt.where(
                (InternationalTransfer.sender_id == user_uuid) | (InternationalTransfer.recipient_id == user_uuid)
            )
        except ValueError:
            pass
    stmt = stmt.order_by(InternationalTransfer.created_at.desc()).limit(limit).offset((page - 1) * limit)
    transfers = list((await db.execute(stmt)).scalars().all())

    total = (await db.execute(select(func.count()).select_from(InternationalTransfer))).scalar_one()

    user_ids = {t.sender_id for t in transfers} | {t.recipient_id for t in transfers}
    users_by_id: dict[uuid.UUID, User] = {}
    if user_ids:
        result = await db.execute(select(User).where(User.id.in_(user_ids)))
        users_by_id = {u.id: u for u in result.scalars().all()}

    return transfers, users_by_id, total
