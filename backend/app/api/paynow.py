"""Paynow (Zimbabwe) collections.

    POST /api/wallet/topup/paynow                 start a top-up (EcoCash/OneMoney/InnBucks/O'mari or card page)
    GET  /api/wallet/topup/paynow/{reference}     status (polls Paynow while pending)
    POST /api/payment-links/{link_id}/pay-paynow  pay a USD payment link / contribution (public pay page)
    GET  /api/paynow/{reference}                  public status of a link payment
    POST /api/paynow/{reference}/otp              O'mari one-time code
    POST /api/webhooks/paynow                     Paynow status update (hash-checked, then confirmed by polling)
"""
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.ledger import FundingRequest
from app.payments import paynow_service as svc
from app.schemas.base import CamelModel

router = APIRouter(tags=["paynow"])


class TopupIn(CamelModel):
    amount: str
    method: str
    phone: str | None = None


class LinkPayIn(CamelModel):
    method: str
    amount: str | None = None
    phone: str | None = None
    payer_name: str | None = None
    payer_email: str | None = None


class OtpIn(CamelModel):
    otp: str


@router.post("/api/wallet/topup/paynow", dependencies=[Depends(rate_limit("paynow-topup", 20, 3600))])
async def topup(body: TopupIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
                x_client_platform: str | None = Header(default=None)) -> dict:
    return await svc.start_topup(db, user_id, amount=body.amount, method=body.method, phone=body.phone,
                                 platform=x_client_platform)


@router.get("/api/wallet/topup/paynow/{reference}", dependencies=[Depends(rate_limit("paynow-status", 120, 600))])
async def topup_status(reference: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    f = await svc.lock(db, reference)
    if f is None or f.user_id != user_id:
        raise ApiError("Top-up not found", status_code=404)
    await svc.refresh(db, f)
    return svc.status_dict(f)


@router.post("/api/payment-links/{link_id}/pay-paynow", status_code=201,
             dependencies=[Depends(rate_limit("paynow-link", 20, 600))])
async def pay_link(link_id: str, body: LinkPayIn, db: AsyncSession = Depends(get_db)) -> dict:
    return await svc.start_link_payment(db, link_id, amount=body.amount, method=body.method, phone=body.phone,
                                        payer_name=body.payer_name, payer_email=body.payer_email)


@router.get("/api/paynow/{reference}", dependencies=[Depends(rate_limit("paynow-status", 120, 600))])
async def link_status(reference: str, db: AsyncSession = Depends(get_db)) -> dict:
    f = await svc.lock(db, reference)
    if f is None or f.purpose == "wallet_topup":
        raise ApiError("Payment not found", status_code=404)
    await svc.refresh(db, f)
    return svc.status_dict(f)


@router.post("/api/paynow/{reference}/otp", dependencies=[Depends(rate_limit("paynow-otp", 10, 600))])
async def otp(reference: str, body: OtpIn, db: AsyncSession = Depends(get_db)) -> dict:
    f = (await db.execute(select(FundingRequest).where(FundingRequest.reference == reference,
                                                       FundingRequest.provider == svc.PROVIDER))).scalar_one_or_none()
    if f is None or f.status != "pending":
        raise ApiError("Payment not found", status_code=404)
    return await svc.submit_otp(db, reference, body.otp)


@router.post("/api/webhooks/paynow")
@router.post("/webhooks/paynow", include_in_schema=False)
async def webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    body = (await request.body()).decode("utf-8", errors="replace")
    return {"status": await svc.handle_update(db, body)}
