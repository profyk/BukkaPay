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
