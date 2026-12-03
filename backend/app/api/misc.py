from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.user import User
from app.schemas.base import CamelModel
from app.schemas.misc import (
    ContactResponse,
    CreateContactRequest,
    CreatePaymentRequestRequest,
    PaymentRequestResponse,
    PayPaymentRequestRequest,
    PublicUser,
)
from app.services import beneficiary_service, misc_service

router = APIRouter(prefix="/api", tags=["misc"])


@router.get("/contacts")
async def list_contacts(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[ContactResponse]:
    contacts = await misc_service.get_contacts(db, user_id)
    return [ContactResponse.model_validate(c) for c in contacts]


@router.post("/contacts", status_code=201)
async def create_contact(
    body: CreateContactRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> ContactResponse:
    contact = await misc_service.create_contact(
        db, user_id, name=body.name, username=body.username, color=body.color, is_favorite=body.is_favorite
    )
    return ContactResponse.model_validate(contact)


class AddBeneficiaryRequest(CamelModel):
    identifier: str  # @username, mobile number or wallet ID
    nickname: str | None = None
    is_favorite: bool | None = None


class UpdateBeneficiaryRequest(CamelModel):
    nickname: str | None = None
    is_favorite: bool | None = None


@router.get("/beneficiaries")
async def list_beneficiaries(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await beneficiary_service.list_beneficiaries(db, user_id)


@router.post("/beneficiaries", dependencies=[Depends(rate_limit("recipient-lookup", 40, 60))])
async def add_beneficiary(
    body: AddBeneficiaryRequest, response: Response, user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    beneficiary, created = await beneficiary_service.add_beneficiary(
        db, user_id, identifier=body.identifier, nickname=body.nickname, is_favorite=body.is_favorite)
    response.status_code = 201 if created else 200
    return beneficiary


@router.patch("/beneficiaries/{beneficiary_id}")
async def update_beneficiary(
    beneficiary_id: str, body: UpdateBeneficiaryRequest, user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await beneficiary_service.update_beneficiary(
        db, user_id, beneficiary_id, nickname=body.nickname, is_favorite=body.is_favorite)


@router.delete("/beneficiaries/{beneficiary_id}")
async def remove_beneficiary(
    beneficiary_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
) -> dict:
    await beneficiary_service.remove_beneficiary(db, user_id, beneficiary_id)
    return {"success": True}


async def _with_requester(db: AsyncSession, request) -> PaymentRequestResponse:
    result = await db.execute(select(User).where(User.id == request.user_id))
    requester = result.scalar_one_or_none()
    payload = PaymentRequestResponse.model_validate(request)
    payload.requester = PublicUser.model_validate(requester) if requester else None
    return payload


@router.post("/payment-requests", status_code=201)
async def create_payment_request(
    body: CreatePaymentRequestRequest,
    user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> PaymentRequestResponse:
    request = await misc_service.create_payment_request(
        db, user_id, amount=body.amount, currency=body.currency, recipient_name=body.recipient_name,
        recipient_phone=body.recipient_phone, payer=body.payer, description=body.description,
        expires_in_hours=body.expires_in_hours,
    )
    return await _with_requester(db, request)


@router.post("/payment-requests/{request_id}/pay")
async def pay_payment_request(
    request_id: str, body: PayPaymentRequestRequest, user_id=Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services import pin_service

    await pin_service.verify_pin(db, user_id, body.pin)
    return await misc_service.pay_payment_request(db, request_id, user_id, from_card_id=body.from_card_id)


@router.post("/payment-requests/{request_id}/cancel")
async def cancel_payment_request(
    request_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
) -> PaymentRequestResponse:
    return PaymentRequestResponse.model_validate(await misc_service.cancel_payment_request(db, request_id, user_id))


@router.post("/payment-requests/{request_id}/decline")
async def decline_payment_request(
    request_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
) -> PaymentRequestResponse:
    return PaymentRequestResponse.model_validate(await misc_service.decline_payment_request(db, request_id, user_id))


@router.get("/payment-requests/incoming")
async def incoming_payment_requests(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
) -> list[PaymentRequestResponse]:
    from sqlalchemy import select

    from app.models.misc import PaymentRequest

    rows = (await db.execute(select(PaymentRequest).where(PaymentRequest.payer_user_id == user_id)
                             .order_by(PaymentRequest.created_at.desc()))).scalars()
    return [await _with_requester(db, r) for r in rows]


@router.get("/payment-requests/{request_id}")
async def get_payment_request(request_id: str, db: AsyncSession = Depends(get_db)) -> PaymentRequestResponse:
    request = await misc_service.get_payment_request(db, request_id)
    if request is None:
        raise ApiError("Payment request not found", status_code=404)
    return await _with_requester(db, request)


@router.get("/payment-requests")
async def list_payment_requests(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[PaymentRequestResponse]:
    requests = await misc_service.get_payment_requests_by_user(db, user_id)
    return [PaymentRequestResponse.model_validate(r) for r in requests]
