"""Move money between the customer's LB (local) and IB (USD) wallets: market rate, fee on top.

    POST /api/wallets/move-currency/quote   {fromCurrency, toCurrency, amount}
    POST /api/wallets/move-currency         {fromCurrency, toCurrency, amount, expectedReceive, pin}
"""

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.user import User
from app.schemas.base import CamelModel
from app.services import pin_service
from app.wallets import move

router = APIRouter(prefix="/api/wallets/move-currency", tags=["wallets"])


class MoveIn(CamelModel):
    from_currency: str
    to_currency: str
    amount: str
    expected_receive: str | None = None
    pin: str | None = None


def _dec(value: str | None, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation as e:
        raise ApiError(f"Invalid {field}") from e


@router.post("/quote")
async def quote(body: MoveIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    q = await move.quote(db, user, from_currency=body.from_currency, to_currency=body.to_currency,
                         amount=_dec(body.amount, "amount"))
    return q.as_dict()


@router.post("", dependencies=[Depends(rate_limit("wallet-move", 30, 3600))])
async def execute(body: MoveIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    await pin_service.verify_pin(db, user_id, body.pin)
    return await move.execute(db, user_id, from_currency=body.from_currency, to_currency=body.to_currency,
                              amount=_dec(body.amount, "amount"),
                              expected_receive=_dec(body.expected_receive, "expected amount"))


# ─── Portfolio: IB + LB combined (for the dual-wallet header) ──────────────

portfolio_router = APIRouter(prefix="/api/wallets", tags=["wallets"])


@portfolio_router.get("/portfolio")
async def portfolio(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """The customer's IB (USD) and LB (local) balances and their combined total
    in either currency at the live mid rate (display only; moves are quoted)."""
    from sqlalchemy import select

    from app.models.wallet import WalletCard
    from app.wallets import provisioning

    rows = (await db.execute(select(WalletCard).where(
        WalletCard.user_id == user_id, WalletCard.wallet_type.in_((provisioning.CORE, provisioning.LOCAL))))).scalars()
    ib = lb = None
    for w in rows:
        if w.wallet_type == provisioning.CORE:
            ib = w
        else:
            lb = w
    out: dict = {"ib": None, "lb": None, "rate": None, "totalUsd": None, "totalLocal": None, "localCurrency": None}
    if ib is not None:
        out["ib"] = {"id": str(ib.id), "currency": ib.currency, "balance": f"{ib.balance:.2f}"}
        out["totalUsd"] = f"{ib.balance:.2f}"
    if lb is not None:
        out["lb"] = {"id": str(lb.id), "currency": lb.currency, "balance": f"{lb.balance:.2f}"}
        out["localCurrency"] = lb.currency
        out["totalLocal"] = f"{lb.balance:.2f}"
    if ib is not None and lb is not None:
        try:
            rate, source = await move._rate(db, lb.currency, ib.currency)  # 1 local = rate USD
        except ApiError:
            return out
        if rate > 0:
            cent = Decimal("0.01")
            out["rate"] = {"from": lb.currency, "to": ib.currency, "value": str(rate), "source": source}
            out["totalUsd"] = str((ib.balance + lb.balance * rate).quantize(cent))
            out["totalLocal"] = str((lb.balance + ib.balance / rate).quantize(cent))
    return out
