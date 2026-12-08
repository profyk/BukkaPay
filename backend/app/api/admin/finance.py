from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.errors import ApiError
from app.db.deps import get_db
from app.schemas.admin import (
    AdminPaymentLinksListResponse,
    AdminTransactionsListResponse,
    AdminWalletsListResponse,
    FlagTransactionResponse,
    InternationalTransfersListResponse,
    UpdatePaymentLinkStatusRequest,
    WalletActionRequest,
    WalletActionResponse,
)
from app.services import admin_finance_service as svc

router = APIRouter(tags=["admin-finance"])


def _pages(total: int, limit: int) -> int:
    return -(-total // limit)


@router.get("/transactions")
async def list_transactions(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    user_id: str | None = Query(default=None),
    _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db),
) -> AdminTransactionsListResponse:
    rows, total = await svc.list_transactions(db, page=page, limit=limit, user_id=user_id)
    transactions = [
        {**{c.name: getattr(tx, c.name) for c in tx.__table__.columns}, "user": user}
        for tx, user in rows
    ]
    return AdminTransactionsListResponse.model_validate({
        "transactions": transactions,
        "pagination": {"page": page, "limit": limit, "total": total, "pages": _pages(total, limit)},
    })


@router.post("/transactions/flag/{transaction_id}")
async def flag_transaction(
    transaction_id: str, _ctx: AdminContext = Depends(require("compliance.manage"))
) -> FlagTransactionResponse:
    result = await svc.flag_transaction(transaction_id)
    return FlagTransactionResponse.model_validate(result)


@router.delete("/transactions/{transaction_id}")
async def delete_transaction(
    transaction_id: str, _ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db)
) -> dict:
    await svc.delete_transaction(db, transaction_id)
    return {"success": True}


@router.get("/wallets/overview")
async def wallets_overview(_ctx: AdminContext = Depends(require("wallets.view")),
                           db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await svc.wallet_overview(db)


@router.get("/wallets/{card_id}/activity")
async def wallet_activity(card_id: str, _ctx: AdminContext = Depends(require("wallets.view")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    """One wallet: its ledger postings, open card holds and recent transactions (read-only)."""
    from sqlalchemy import or_, select

    from app.models.cards import CardAuthorization
    from app.models.ledger import JournalEntry, JournalLine, LedgerAccount
    from app.models.wallet import Transaction

    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Wallet not found", status_code=404)
    acct = (await db.execute(select(LedgerAccount).where(LedgerAccount.wallet_card_id == card.id))).scalar_one_or_none()
    lines = []
    if acct is not None:
        for ln, e in (await db.execute(
            select(JournalLine, JournalEntry).join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == acct.id).order_by(JournalEntry.posted_at.desc()).limit(50)
        )).all():
            lines.append({"reference": e.reference, "kind": e.kind, "description": e.description,
                          "debit": f"{ln.debit:.2f}", "credit": f"{ln.credit:.2f}", "postedAt": e.posted_at.isoformat(),
                          "sealed": bool(e.seal)})
    holds = (await db.execute(
        select(CardAuthorization).where(CardAuthorization.status == "approved",
                                        or_(CardAuthorization.wallet_card_id == card.id,
                                            CardAuthorization.secondary_wallet_card_id == card.id))
        .order_by(CardAuthorization.created_at.desc()).limit(20))).scalars()
    txns = (await db.execute(select(Transaction).where(Transaction.card_id == card.id)
                             .order_by(Transaction.created_at.desc()).limit(30))).scalars()
    return {
        "ledgerAccount": {"code": acct.code, "balance": f"{acct.balance:.2f}"} if acct else None,
        "postings": lines,
        "openHolds": [{"merchant": a.merchant_name, "amount": f"{a.amount:.2f}", "currency": a.currency,
                       "held": f"{(a.held_amount if a.wallet_card_id == card.id else a.secondary_held_amount):.2f}",
                       "createdAt": a.created_at.isoformat()} for a in holds],
        "transactions": [{"title": t.title, "category": t.category, "amount": f"{t.amount:.2f}",
                          "type": str(getattr(t.type, "value", t.type)), "createdAt": t.created_at.isoformat()}
                         for t in txns],
    }


@router.get("/wallets")
async def list_wallets(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    user_id: str | None = Query(default=None), search: str | None = Query(default=None, max_length=120),
    wallet_type: str | None = Query(default=None, alias="walletType"),
    currency: str | None = Query(default=None, max_length=3),
    status: str | None = Query(default=None), sort: str = Query(default="newest"),
    _ctx: AdminContext = Depends(require("wallets.view")), db: AsyncSession = Depends(get_db),
) -> AdminWalletsListResponse:
    from app.cards import service as card_service
    from app.wallets import balances

    rows, total = await svc.list_wallets(db, page=page, limit=limit, user_id=user_id, search=search,
                                         wallet_type=wallet_type, currency=currency, status=status, sort=sort)
    ids = [card.id for card, _ in rows]
    held = await balances.held_by_wallet(db, ids)
    cards = await card_service.live_cards_by_wallet(db, ids)
    wallets = []
    for card, user in rows:
        status_ = "blocked" if card.blocked else "frozen" if card.frozen else "active"
        h = held.get(card.id) or 0
        issued = cards.get(card.id)
        wallets.append({
            **{c.name: getattr(card, c.name) for c in card.__table__.columns},
            "balance": card.balance, "status": status_, "held": h, "available": card.balance,
            "cardStatus": issued.status if issued else None,
            "userEmail": user.email, "userName": user.name, "userId": user.id,
        })
    return AdminWalletsListResponse.model_validate({
        "wallets": wallets,
        "pagination": {"page": page, "limit": limit, "total": total, "pages": _pages(total, limit)},
    })


async def _wallet_card_response(db: AsyncSession, card, success_extra: dict | None = None) -> dict:
    # `updated_at` has an onupdate=func.now() server default, so after a
    # flush it's marked expired — a plain getattr() would try a lazy sync
    # load outside SQLAlchemy's async greenlet bridge and blow up with
    # MissingGreenlet. Refresh explicitly first.
    await db.refresh(card)
    payload = {"success": True, "card": {c.name: getattr(card, c.name) for c in card.__table__.columns}}
    if success_extra:
        payload.update(success_extra)
    return payload


@router.patch("/wallets/{card_id}/freeze")
async def freeze_wallet(
    card_id: str, body: WalletActionRequest, _ctx: AdminContext = Depends(require("wallets.restrict")), db: AsyncSession = Depends(get_db)
) -> WalletActionResponse:
    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Card not found", status_code=404)
    frozen = body.frozen is not False
    await svc.set_card_frozen(card, frozen)
    await db.flush()
    return WalletActionResponse.model_validate(await _wallet_card_response(db, card, {"frozen": frozen}))


@router.patch("/wallets/{card_id}/block")
async def block_wallet(
    card_id: str, _ctx: AdminContext = Depends(require("wallets.restrict")), db: AsyncSession = Depends(get_db)
) -> WalletActionResponse:
    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Card not found", status_code=404)
    await svc.set_card_blocked(card, True)
    await db.flush()
    return WalletActionResponse.model_validate(await _wallet_card_response(db, card))


@router.patch("/wallets/{card_id}/unblock")
async def unblock_wallet(
    card_id: str, ctx: AdminContext = Depends(require("wallets.restrict")), db: AsyncSession = Depends(get_db)
) -> dict:
    """Unblocking is maker-checker: this files an approval request."""
    from app.governance import approvals

    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Card not found", status_code=404)
    req = await approvals.request(db, ctx, action="wallet.unblock", payload={"card_id": str(card.id)},
                                  reason="Unblock requested from the wallets screen")
    return {"success": True, "pendingApproval": True, "approvalId": str(req.id)}


@router.patch("/wallets/{card_id}/flag")
async def flag_wallet(
    card_id: str, _ctx: AdminContext = Depends(require("wallets.restrict")), db: AsyncSession = Depends(get_db)
) -> WalletActionResponse:
    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Card not found", status_code=404)
    await svc.set_card_flagged(card, True)
    await db.flush()
    return WalletActionResponse.model_validate(await _wallet_card_response(db, card))


@router.patch("/wallets/{card_id}/unflag")
async def unflag_wallet(
    card_id: str, _ctx: AdminContext = Depends(require("wallets.restrict")), db: AsyncSession = Depends(get_db)
) -> WalletActionResponse:
    card = await svc.get_wallet_card(db, card_id)
    if card is None:
        raise ApiError("Card not found", status_code=404)
    await svc.set_card_flagged(card, False)
    await db.flush()
    return WalletActionResponse.model_validate(await _wallet_card_response(db, card))


@router.get("/payment-links")
async def list_payment_links(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None),
    _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db),
) -> AdminPaymentLinksListResponse:
    rows, total = await svc.list_payment_links(db, page=page, limit=limit, status=status)
    links = [
        {**{c.name: getattr(link, c.name) for c in link.__table__.columns}, "user": user}
        for link, user in rows
    ]
    return AdminPaymentLinksListResponse.model_validate({
        "paymentLinks": links,
        "pagination": {"page": page, "limit": limit, "total": total, "pages": _pages(total, limit)},
    })


@router.patch("/payment-links/{link_id}/status")
async def update_payment_link_status(
    link_id: str, body: UpdatePaymentLinkStatusRequest, _ctx: AdminContext = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    link = await svc.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    link = await svc.update_payment_link_status(db, link, body.status)
    await db.flush()
    await db.refresh(link)
    return {"success": True, "paymentLink": {c.name: getattr(link, c.name) for c in link.__table__.columns}}


@router.delete("/payment-links/{link_id}")
async def delete_payment_link(
    link_id: str, _ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db),
) -> dict:
    link = await svc.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    await svc.delete_payment_link(db, link)
    return {"success": True}


@router.get("/international-transfers")
async def list_international_transfers(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=200),
    user_id: str | None = Query(default=None),
    _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db),
) -> InternationalTransfersListResponse:
    transfers, users_by_id, total = await svc.list_international_transfers(db, page=page, limit=limit, user_id=user_id)

    def _user_summary(user_id):
        u = users_by_id.get(user_id)
        if u is None:
            return {"id": user_id, "name": "Unknown", "username": "", "email": ""}
        return {"id": u.id, "name": u.name, "username": u.username, "email": u.email}

    rows = [
        {
            **{c.name: getattr(t, c.name) for c in t.__table__.columns},
            "sender": _user_summary(t.sender_id),
            "recipient": _user_summary(t.recipient_id),
        }
        for t in transfers
    ]
    return InternationalTransfersListResponse.model_validate({
        "transfers": rows,
        "pagination": {"page": page, "limit": limit, "total": total, "pages": _pages(total, limit)},
    })
