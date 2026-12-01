"""What is pending on each wallet. The ledger has already moved held money out
of the wallet (wallet → card holds / payout holds), so `wallet.balance` is what
the customer can spend now; this reports the amounts still pending."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cards import CardAuthorization
from app.models.ledger import WithdrawalRequest


async def held_by_wallet(db: AsyncSession, wallet_ids) -> dict:
    ids = list(wallet_ids)
    out: dict = defaultdict(lambda: Decimal("0.00"))
    if not ids:
        return out
    for wid, amt in (await db.execute(
        select(CardAuthorization.wallet_card_id, func.coalesce(func.sum(CardAuthorization.held_amount), 0))
        .where(CardAuthorization.wallet_card_id.in_(ids), CardAuthorization.status == "approved")
        .group_by(CardAuthorization.wallet_card_id)
    )).all():
        out[wid] += Decimal(amt)
    for wid, amt in (await db.execute(  # the second wallet of a split card payment
        select(CardAuthorization.secondary_wallet_card_id,
               func.coalesce(func.sum(CardAuthorization.secondary_held_amount), 0))
        .where(CardAuthorization.secondary_wallet_card_id.in_(ids), CardAuthorization.status == "approved")
        .group_by(CardAuthorization.secondary_wallet_card_id)
    )).all():
        out[wid] += Decimal(amt)
    for wid, amt in (await db.execute(
        select(WithdrawalRequest.wallet_card_id,
               func.coalesce(func.sum(WithdrawalRequest.amount + WithdrawalRequest.fee), 0))
        .where(WithdrawalRequest.wallet_card_id.in_(ids), WithdrawalRequest.status == "submitted")
        .group_by(WithdrawalRequest.wallet_card_id)
    )).all():
        out[wid] += Decimal(amt)
    return out
