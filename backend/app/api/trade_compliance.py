"""Customer and business routes for trade compliance (app.trade_compliance).

    GET  /api/compliance/profile                      tier, limits, allowances, what the next tier needs
    POST /api/compliance/profile/address              residential address + proof (verified by compliance)
    POST /api/compliance/profile/source-of-funds      description + optional evidence
    POST /api/compliance/profile/tcs-pin              SARS Tax Compliance Status PIN (verified by compliance)
    GET  /api/compliance/bop-codes                    verified outward BoP categories
    GET  /api/merchants/{id}/compliance               the business record (Tier 3) and beneficial owners
    POST /api/merchants/{id}/compliance               CIPC number, SARS tax and customs codes, bank proof
    POST /api/merchants/{id}/beneficial-owners        add an owner;  DELETE …/{owner_id} marks removed (kept)
    POST /api/trade-payments                          start a trade payment (gate → auto / EDD / documents)
    GET  /api/trade-payments, /api/trade-payments/{id}
    PATCH /api/trade-payments/{id}                    add the BoP category
    POST /api/trade-payments/{id}/cancel
    GET  /api/trade-documents                         my documents, including awaited customs documents
    POST /api/trade-documents/{id}                    classify an upload (kind, number) and attach it
"""
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.merchant import Merchant
from app.models.trade_compliance import BeneficialOwner, BopCode
from app.models.user import User
from app.schemas.base import CamelModel
from app.trade_compliance import documents, payments, profile

router = APIRouter(tags=["trade-compliance"])


@router.get("/api/compliance/profile")
async def my_profile(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await profile.as_dict(db, await profile.for_user(db, user))


class AddressIn(CamelModel):
    address: str
    document_id: str | None = None


@router.post("/api/compliance/profile/address")
async def submit_address(body: AddressIn, user: User = Depends(get_current_user),
                         db: AsyncSession = Depends(get_db)) -> dict:
    return await profile.as_dict(db, await profile.submit_address(db, user, address=body.address,
                                                                  document_id=body.document_id))


class SofIn(CamelModel):
    description: str
    document_id: str | None = None


@router.post("/api/compliance/profile/source-of-funds")
async def submit_sof(body: SofIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await profile.as_dict(db, await profile.submit_source_of_funds(db, user, description=body.description,
                                                                          document_id=body.document_id))


class TcsIn(CamelModel):
    pin: str
    expires_on: str | None = None
    document_id: str | None = None


@router.post("/api/compliance/profile/tcs-pin", dependencies=[Depends(rate_limit("tcs-pin", 10, 3600))])
async def submit_tcs(body: TcsIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await profile.as_dict(db, await profile.submit_tcs_pin(db, user, pin=body.pin, expires_on=body.expires_on,
                                                                  document_id=body.document_id))


@router.get("/api/compliance/bop-codes")
async def bop_codes(_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(BopCode).where(BopCode.active.is_(True), BopCode.verified.is_(True),
                                                   BopCode.direction == "outward").order_by(BopCode.code))).scalars()
    return [{"code": b.code, "description": b.description, "advanceImport": b.advance_import} for b in rows]


async def _own_merchant(db: AsyncSession, user: User, merchant_id: str) -> Merchant:
    try:
        m = await db.get(Merchant, uuid.UUID(merchant_id))
    except ValueError:
        m = None
    if m is None or m.user_id != user.id:
        raise ApiError("Business not found", status_code=404)
    return m


@router.get("/api/merchants/{merchant_id}/compliance")
async def business_profile(merchant_id: str, user: User = Depends(get_current_user),
                           db: AsyncSession = Depends(get_db)) -> dict:
    m = await _own_merchant(db, user, merchant_id)
    return await profile.as_dict(db, await profile.for_merchant(db, m))


@router.post("/api/merchants/{merchant_id}/compliance")
async def business_submit(merchant_id: str, body: dict, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)) -> dict:
    m = await _own_merchant(db, user, merchant_id)
    return await profile.as_dict(db, await profile.submit_business(db, m, user, body))


@router.post("/api/merchants/{merchant_id}/beneficial-owners", status_code=201)
async def add_owner(merchant_id: str, body: dict, user: User = Depends(get_current_user),
                    db: AsyncSession = Depends(get_db)) -> dict:
    m = await _own_merchant(db, user, merchant_id)
    return profile.owner_dict(await profile.add_owner(db, m, user, body))


@router.delete("/api/merchants/{merchant_id}/beneficial-owners/{owner_id}")
async def remove_owner(merchant_id: str, owner_id: str, user: User = Depends(get_current_user),
                       db: AsyncSession = Depends(get_db)) -> dict:
    m = await _own_merchant(db, user, merchant_id)
    try:
        bo = await db.get(BeneficialOwner, uuid.UUID(owner_id))
    except ValueError:
        bo = None
    if bo is None or bo.merchant_id != m.id or bo.removed_at is not None:
        raise ApiError("Owner not found", status_code=404)
    bo.removed_at = datetime.now(UTC)  # kept on the register's history (FICA)
    await profile.for_merchant(db, m)
    return {"success": True}


@router.post("/api/trade-payments", status_code=201, dependencies=[Depends(rate_limit("trade-payment", 30, 3600))])
async def create_trade_payment(body: dict, user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> dict:
    """Authorised with the PIN (or Face ID / fingerprint confirmation) like every payment: it may execute at once,
    or later when the compliance officer approves it."""
    from app.services import pin_service

    await pin_service.verify_pin(db, user.id, body.get("pin"))
    return await payments.as_dict(db, await payments.create(db, user, body))


@router.get("/api/trade-payments")
async def my_trade_payments(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await payments.listing(db, user_id=user.id)


async def _mine(db: AsyncSession, user: User, tp_id: str, *, lock: bool = False):
    tp = await payments.get(db, tp_id, lock=lock)
    if tp.payer_user_id != user.id:
        raise ApiError("Trade payment not found", status_code=404)
    return tp


@router.get("/api/trade-payments/{tp_id}")
async def my_trade_payment(tp_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    return await payments.as_dict(db, await _mine(db, user, tp_id), events=True)


class TradePaymentPatch(CamelModel):
    bop_code: str | None = None


@router.patch("/api/trade-payments/{tp_id}")
async def patch_trade_payment(tp_id: str, body: TradePaymentPatch, user: User = Depends(get_current_user),
                              db: AsyncSession = Depends(get_db)) -> dict:
    tp = await _mine(db, user, tp_id, lock=True)
    if tp.status != "pending_documents":
        raise ApiError(f"This payment is {tp.status}", status_code=409)
    if body.bop_code is not None:
        if tp.kind != "cross_border":
            raise ApiError("Domestic payments have no BoP category")
        tp.bop_code = await payments._bop(db, body.bop_code)
    return await payments.as_dict(db, await payments.evaluate(db, tp, actor=str(user.id)))


@router.post("/api/trade-payments/{tp_id}/cancel")
async def cancel_trade_payment(tp_id: str, user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> dict:
    return await payments.as_dict(db, await payments.cancel(db, user, tp_id))


@router.get("/api/trade-documents")
async def my_documents(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await documents.mine(db, user.id)


class ClassifyIn(CamelModel):
    kind: str
    reference: str | None = None
    trade_payment_id: str | None = None


@router.post("/api/trade-documents/{doc_id}")
async def classify_document(doc_id: str, body: ClassifyIn, user: User = Depends(get_current_user),
                            db: AsyncSession = Depends(get_db)) -> dict:
    doc = await documents.classify(db, user.id, doc_id, kind=body.kind, reference=body.reference,
                                   trade_payment_id=body.trade_payment_id)
    if doc.trade_payment_id:  # new evidence: the payment is assessed again
        tp = await payments.get(db, str(doc.trade_payment_id), lock=True)
        if tp.status == "pending_documents":
            await payments.evaluate(db, tp, actor=str(user.id))
    return documents.as_dict(doc)
