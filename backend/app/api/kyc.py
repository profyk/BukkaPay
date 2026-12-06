"""Identity verification (KYC) for customers. Records and rules: app.kyc.records; Smile ID: app.kyc.smile."""
from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.kyc import records, smile
from app.models.user import User
from app.schemas.base import CamelModel
from app.schemas.kyc import KycStatusResponse, KycSubmitRequest
from app.services import kyc_service

router = APIRouter(prefix="/api/kyc", tags=["kyc"])
public_router = APIRouter(tags=["kyc"])


@router.get("/options")
async def kyc_options(user: User = Depends(get_current_user)) -> dict:
    """How this customer verifies: with Smile ID (selfie with liveness + document, checked automatically) or with
    photos reviewed by the compliance team; plus the consent wording to show and record."""
    from app.integrations import smileid

    method = "smileid" if smile.mode() == "smileid" else "manual"
    return {"method": method, "consent": {"version": records.CONSENT_VERSION, "text": records.CONSENT_TEXT},
            "smileProduct": smileid.plan_for(user.residence_country, "national_id").product if method == "smileid"
            else None}


@router.post("/submit", dependencies=[Depends(rate_limit("kyc-submit", 10, 3600))])
async def submit_kyc(
    body: KycSubmitRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> KycStatusResponse:
    updated = await kyc_service.submit_kyc(
        db, user, full_name=body.full_name, document_type=body.document_type, document_number=body.document_number,
        photo_url=body.photo_url, document_front_url=body.document_front_url,
        document_back_url=body.document_back_url, consent=bool(body.consent),
    )
    return await _status(db, updated)


async def _status(db: AsyncSession, user: User) -> KycStatusResponse:
    out = KycStatusResponse.model_validate(user)
    sub = await records.latest(db, user.id)
    if sub is not None:
        docs = await records.documents_of(db, sub.id)
        out.kyc_document_photos = any(d.kind and d.kind.endswith("selfie") for d in docs)
        out.kyc_method = sub.method
    return out


@router.get("/status")
async def get_kyc_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
                         ) -> KycStatusResponse:
    return await _status(db, user)


@router.get("/records")
async def my_records(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> dict:
    """POPIA s23: what BukkaPay holds about the customer's identity verification."""
    return await records.customer_records(db, user.id)


class SmileStartIn(CamelModel):
    full_name: str
    document_type: str
    document_number: str
    consent: bool = False


@router.post("/smile/start", dependencies=[Depends(rate_limit("kyc-smile-start", 10, 3600))])
async def smile_start(body: SmileStartIn, user: User = Depends(get_current_user),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return await smile.start(db, user, full_name=body.full_name, document_type=body.document_type,
                             document_number=body.document_number, consent=body.consent)


# ─── the verification page (pay.bukkapay.com/verify/<session>): the session id is the only key ───


@public_router.get("/api/public/kyc/smile/{session}",
                   dependencies=[Depends(rate_limit("kyc-smile-session", 30, 600))])
async def smile_session(session: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await smile.session_config(db, session)


class SmileSubmittedIn(CamelModel):
    job_id: str | None = None


@public_router.post("/api/public/kyc/smile/{session}/submitted",
                    dependencies=[Depends(rate_limit("kyc-smile-session", 30, 600))])
async def smile_submitted(session: str, body: SmileSubmittedIn, db: AsyncSession = Depends(get_db)) -> dict:
    return await smile.submitted(db, session, body.job_id)


@public_router.post("/api/webhooks/smileid", dependencies=[Depends(rate_limit("smileid-hook", 600, 60))])
async def smile_webhook(request: Request, db: AsyncSession = Depends(get_db),
                        response_signature: str | None = Header(default=None),
                        response_timestamp: str | None = Header(default=None)) -> dict:
    from app.integrations import smileid

    if not smileid.verify_webhook(response_signature, response_timestamp):
        from app.core.logging import log

        log.warning("smileid_webhook_bad_signature")
        raise ApiError("Invalid signature", status_code=401)
    try:
        body = await request.json()
    except ValueError as e:
        raise ApiError("Invalid body") from e
    if not isinstance(body, dict):
        raise ApiError("Invalid body")
    return {"result": await smile.handle_webhook(db, body)}
