"""Card top-ups (South Africa, Botswana and the rest of Southern Africa).

    GET  /api/wallet/topup/card/options         what this customer can do (acquirer, currency, limits, fee)
    POST /api/wallet/topup/card                 start: returns the acquirer's hosted page
    GET  /api/wallet/topup/card/{reference}     status (asks the acquirer while pending)
    GET  /api/card-topup/return                 browser return from the hosted page → back into the app
    POST /api/webhooks/card-topup/{acquirer}    acquirer notification: only triggers a server-side check
    POST /api/dev/card-topup/{reference}        sandbox only: simulate the card result

Admin (permission reconciliation.resolve):
    GET  /api/admin/card-topups?status=review
    POST /api/admin/card-topups/{reference}/decision     {"decision": "credit" | "refund", "note"}
    POST /api/admin/card-topups/{reference}/chargeback   {"amount"?, "reason"}
    POST /api/admin/card-topups/settlements              acquirer paid into the trust account
"""
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.api.deps import get_current_user_id
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.integrations import card_acquirers as acq
from app.models.ledger import FundingRequest
from app.models.user import User
from app.payments import card_topup as svc
from app.schemas.base import CamelModel

router = APIRouter(tags=["card-topup"])


class StartIn(CamelModel):
    amount: str


class DecisionIn(CamelModel):
    decision: str
    note: str | None = None


class ChargebackIn(CamelModel):
    amount: str | None = None
    reason: str | None = None


class SettlementIn(CamelModel):
    acquirer: str
    currency: str
    gross: str
    fee: str = "0"
    statement_reference: str


class SimulateIn(CamelModel):
    status: str = "paid"  # paid | failed
    holder_name: str | None = None
    last4: str = "4242"
    amount: str | None = None
    fingerprint: str | None = None


@router.get("/api/wallet/topup/card/options")
async def options(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    return await svc.options(db, user)


@router.post("/api/wallet/topup/card", dependencies=[Depends(rate_limit("card-topup", 10, 3600))])
async def start(body: StartIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db),
                x_client_platform: str | None = Header(default=None)) -> dict:
    return await svc.start(db, user_id, amount=body.amount, platform=x_client_platform)


@router.get("/api/wallet/topup/card/{reference}", dependencies=[Depends(rate_limit("card-topup-status", 120, 600))])
async def status(reference: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    f = await svc.lock(db, reference)
    if f is None or f.user_id != user_id:
        raise ApiError("Top-up not found", status_code=404)
    await svc.refresh(db, f)
    return svc.status_dict(f)


@router.get("/api/card-topup/return")
async def browser_return(ref: str = Query(default=""), db: AsyncSession = Depends(get_db)) -> RedirectResponse:
    """The redirect proves nothing: it only triggers a server-side check, then sends the customer back."""
    app_url = get_settings().app_url.rstrip("/")
    f = await svc.lock(db, ref) if ref else None
    if f is None:
        return RedirectResponse(f"{app_url}/topup?card=error")
    await svc.refresh(db, f)
    return RedirectResponse(f"{app_url}/topup?card={f.reference}&status={f.status}")


@router.post("/api/webhooks/card-topup/{acquirer}", dependencies=[Depends(rate_limit("card-topup-hook", 600, 60))])
async def notification(acquirer: str, request: Request, ref: str = Query(default=""),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """Nothing in the notification is trusted: we look the top-up up by our own reference (or the
    acquirer's token) and ask the acquirer for the result."""
    if acquirer not in svc.PROVIDERS:
        raise ApiError("Not found", status_code=404)
    token = request.query_params.get("TransactionToken") or request.query_params.get("TransID")
    f = await svc.lock(db, ref) if ref else None
    if f is None and token:
        f = (await db.execute(select(FundingRequest).where(
            FundingRequest.provider_reference == token[:200], FundingRequest.channel == "card")
            .with_for_update())).scalar_one_or_none()
    if f is None:
        return {"status": "ignored"}
    return {"status": await svc.refresh(db, f)}


@router.post("/api/dev/card-topup/{reference}")
async def simulate(reference: str, body: SimulateIn, user_id=Depends(get_current_user_id),
                   db: AsyncSession = Depends(get_db)) -> dict:
    if acq.mode() != "sandbox":
        raise ApiError("Not found", status_code=404)
    f = await svc.lock(db, reference)
    if f is None or f.user_id != user_id:
        raise ApiError("Top-up not found", status_code=404)
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    await acq.SandboxAcquirer.set_result(
        reference, status=body.status, amount=body.amount or str(f.amount), currency=f.currency,
        holderName=body.holder_name or user.kyc_full_name or user.name, last4=body.last4, brand="visa",
        fingerprint=body.fingerprint)
    await svc.refresh(db, f)
    return svc.status_dict(f)


# ─── admin ──────────────────────────────────────────────────────────────────


@router.get("/api/admin/card-topups")
async def admin_list(status: str = Query(default="review"),
                     ctx: AdminContext = Depends(require("reconciliation.run")),
                     db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(FundingRequest).where(
        FundingRequest.channel == "card", FundingRequest.status == status)
        .order_by(FundingRequest.created_at.desc()).limit(200))).scalars().all()
    return [{**svc.status_dict(f), "acquirer": f.provider, "userId": str(f.user_id), "reason": f.review_reason,
             "holderName": f.cardholder_name, "createdAt": f.created_at.isoformat()} for f in rows]


@router.post("/api/admin/card-topups/{reference}/decision")
async def admin_decision(reference: str, body: DecisionIn,
                         ctx: AdminContext = Depends(require("reconciliation.resolve")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    return svc.status_dict(await svc.decide_review(db, reference, decision=body.decision, note=body.note))


@router.post("/api/admin/card-topups/{reference}/chargeback")
async def admin_chargeback(reference: str, body: ChargebackIn,
                           ctx: AdminContext = Depends(require("reconciliation.resolve")),
                           db: AsyncSession = Depends(get_db)) -> dict:
    return await svc.chargeback(db, reference, amount=body.amount, reason=body.reason)


@router.post("/api/admin/card-topups/settlements", status_code=201)
async def admin_settlement(body: SettlementIn, ctx: AdminContext = Depends(require("reconciliation.resolve")),
                           db: AsyncSession = Depends(get_db)) -> dict:
    entry = await svc.record_settlement(db, acquirer=body.acquirer, currency=body.currency, gross=body.gross,
                                        fee=body.fee, statement_reference=body.statement_reference)
    return {"journalEntryId": str(entry.id), "reference": entry.reference}


@router.get("/api/admin/launch/readiness")
async def launch_readiness(ctx: AdminContext = Depends(require("ledger.view")),
                           db: AsyncSession = Depends(get_db)) -> dict:
    """What's set and what's missing for launch: partners (secrets), platform secrets, countries."""
    from app import launch

    return await launch.check(db)
