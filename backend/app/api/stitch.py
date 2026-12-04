from fastapi import APIRouter, Depends, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.schemas.stitch import (
    BanksResponse,
    PayStitchRequest,
    PayStitchResponse,
    PayStitchVerifyRequest,
    PayStitchVerifyResponse,
    StitchStatusResponse,
    TopupInitiateRequest,
    TopupInitiateResponse,
    TopupVerifyRequest,
    TopupVerifyResponse,
    WithdrawRequest,
    WithdrawResponse,
)
from app.services import stitch_service as svc

router = APIRouter(tags=["stitch"])


def _wallet_rails_retired() -> None:
    """Yellow Card replaced Stitch for wallet top-ups and withdrawals (2026-11-30).
    STITCH_WALLET_RAILS=true switches the old routes back on (tests of the legacy flow)."""
    from app.core.config import get_settings
    from app.core.errors import ApiError

    if not get_settings().stitch_wallet_rails:
        raise ApiError("Bank top-ups and withdrawals now go through Yellow Card. Please update the app.",
                       status_code=410)


@router.get("/api/stitch/banks")
async def list_banks() -> BanksResponse:
    return BanksResponse.model_validate({"banks": svc.list_banks()})


@router.get("/api/stitch/status")
async def status() -> StitchStatusResponse:
    return StitchStatusResponse.model_validate({"configured": svc.get_status()})


@router.post("/api/wallet/topup/stitch")
async def topup_initiate(
    body: TopupInitiateRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> TopupInitiateResponse:
    _wallet_rails_retired()
    result = await svc.initiate_topup(
        db, user_id, wallet_card_id=body.wallet_card_id, amount=body.amount, currency=body.currency
    )
    return TopupInitiateResponse.model_validate(result)


@router.get("/api/stitch/topup/callback")
async def topup_callback(
    ref: str = Query(default=""), id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    # Only `ref` and the payment id are read from the redirect; the wallet
    # and amount come from the funding request recorded at initiation.
    url = await svc.topup_callback_redirect(db, ref=ref, payment_request_id=id)
    return RedirectResponse(url)


@router.post("/api/wallet/topup/stitch/verify")
async def topup_verify(
    body: TopupVerifyRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> TopupVerifyResponse:
    result = await svc.verify_topup(db, user_id, payment_request_id=body.payment_request_id)
    return TopupVerifyResponse.model_validate(result)


@router.post("/api/wallet/withdraw/stitch")
async def withdraw(
    body: WithdrawRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> WithdrawResponse:
    from app.services import pin_service

    _wallet_rails_retired()
    await pin_service.verify_pin(db, user_id, body.pin)
    result = await svc.withdraw(
        db, user_id, wallet_card_id=body.wallet_card_id, amount=body.amount, currency=body.currency,
        bank_id=body.bank_id, account_number=body.account_number, account_type=body.account_type,
        account_name=body.account_name,
    )
    return WithdrawResponse.model_validate(result)


@router.post("/api/payment-links/{link_id}/pay-stitch", dependencies=[Depends(rate_limit("link-bank", 20, 600))])
async def pay_stitch(
    link_id: str, body: PayStitchRequest, db: AsyncSession = Depends(get_db)
) -> PayStitchResponse:
    result = await svc.initiate_payment_link_stitch(
        db, link_id, payer_name=body.payer_name, payer_email=body.payer_email, amount=body.amount
    )
    return PayStitchResponse.model_validate(result)


@router.get("/api/stitch/payment-link/callback")
async def payment_link_callback(
    linkId: str = Query(default=""), ref: str = Query(default=""), id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    url = await svc.payment_link_callback_redirect(db, link_id=linkId, ref=ref, payment_request_id=id)
    return RedirectResponse(url)


@router.post("/api/payment-links/{link_id}/pay-stitch/verify", dependencies=[Depends(rate_limit("link-bank", 60, 600))])
async def pay_stitch_verify(
    link_id: str, body: PayStitchVerifyRequest, db: AsyncSession = Depends(get_db)
) -> PayStitchVerifyResponse:
    status = await svc.verify_payment_link_stitch(db, link_id, body.payment_request_id)
    return PayStitchVerifyResponse.model_validate({"status": status})


@router.get("/api/stitch/contribution/callback")
async def contribution_callback(
    ref: str = Query(default=""), id: str | None = Query(default=None), db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    return RedirectResponse(await svc.contribution_callback_redirect(db, ref=ref, payment_request_id=id))


@router.get("/api/wallet/banking-options")
async def banking_options(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """The banks / mobile-money providers this customer can use, from THEIR country:
    available ones carry the route to call; the rest are listed as coming soon."""
    from sqlalchemy import select

    from app.models.user import User
    from app.models.wallet import WalletCard
    from app.network import banking

    user = await db.get(User, user_id)
    default = (await db.execute(select(WalletCard.currency).where(
        WalletCard.user_id == user_id, WalletCard.is_default.is_(True)))).scalar_one_or_none()
    out = await banking.options(db, user.residence_country if user else None)
    out["currency"] = default
    return out
