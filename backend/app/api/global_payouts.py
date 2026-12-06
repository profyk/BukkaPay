"""Merchant global payouts (/api/merchants/{id}/global-payouts…) and their admin review
(/api/admin/global-payouts…). app.payouts.merchant does the work on the shared payout engine."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.merchant import Merchant
from app.models.payouts import Payout, PayoutRecipient
from app.payouts import merchant as mp
from app.schemas.base import CamelModel
from app.services import pin_service

router = APIRouter(prefix="/api", tags=["global-payouts"])
admin_router = APIRouter(tags=["admin-global-payouts"])


class BeneficiaryIn(CamelModel):
    country: str
    currency: str
    method: str
    first_name: str
    last_name: str
    nickname: str | None = None
    bank_name: str | None = None
    bank_code: str | None = None
    branch_code: str | None = None
    account_number: str | None = None
    msisdn: str | None = None
    operator: str | None = None


def _beneficiary(r: PayoutRecipient) -> dict:
    masked = (r.account_number or r.msisdn or "")
    return {"id": str(r.id), "nickname": r.nickname, "name": f"{r.first_name} {r.last_name}", "country": r.country,
            "currency": r.currency, "method": r.method, "bankName": r.bank_name, "operator": r.operator,
            "account": f"•••{masked[-4:]}" if masked else None,
            "createdAt": r.created_at.isoformat() if r.created_at else None}


@router.get("/merchants/{merchant_id}/global-payouts/overview")
async def overview(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    from app.features import service as features
    from app.models.user import User
    from app.payouts.validation import RULES

    merchant, role = await merchant_access(db, merchant_id, user_id, "finance")
    a = await features.evaluate(db, await db.get(User, merchant.user_id), "merchant.global_payouts")
    return {"feature": {"status": a.status, "message": a.message}, "kybStatus": merchant.kyb_status, "role": role,
            "canApprove": role in mp.APPROVERS, "balances": await mp.balances(db, merchant),
            "corridors": [{"country": c, "currency": r.currency, "mobileWallet": bool(r.mobile_operators),
                           "operators": list(r.mobile_operators)} for c, r in RULES.items()],
            "reviewThresholds": await mp.review_thresholds()}


@router.get("/merchants/{merchant_id}/global-payouts/beneficiaries")
async def list_beneficiaries(merchant_id: str, user_id=Depends(get_current_user_id),
                             db: AsyncSession = Depends(get_db)) -> list[dict]:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    rows = (await db.execute(select(PayoutRecipient).where(PayoutRecipient.merchant_id == merchant.id,
                                                           PayoutRecipient.deleted_at.is_(None))
                             .order_by(PayoutRecipient.created_at.desc()))).scalars()
    return [_beneficiary(r) for r in rows]


@router.post("/merchants/{merchant_id}/global-payouts/beneficiaries", status_code=201)
async def add_beneficiary(merchant_id: str, body: BeneficiaryIn, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    return _beneficiary(await mp.add_beneficiary(db, merchant, user_id, body.model_dump()))


@router.delete("/merchants/{merchant_id}/global-payouts/beneficiaries/{recipient_id}", status_code=204)
async def remove_beneficiary(merchant_id: str, recipient_id: str, user_id=Depends(get_current_user_id),
                             db: AsyncSession = Depends(get_db)) -> None:
    from datetime import UTC, datetime

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    r = await mp.beneficiary(db, merchant, recipient_id)
    r.deleted_at = datetime.now(UTC)  # kept for past payouts


class QuoteIn(CamelModel):
    beneficiary_id: str
    source_currency: str
    amount: str
    side: str = "send"
    purpose: str | None = None


@router.post("/merchants/{merchant_id}/global-payouts/quote", status_code=201)
async def quote(merchant_id: str, body: QuoteIn, user_id=Depends(get_current_user_id),
                db: AsyncSession = Depends(get_db)) -> dict:
    from app.ledger import posting

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    ccy = (body.source_currency or "").upper()
    if body.side == "receive":  # the amount is in the beneficiary's currency
        ccy_amount = (await mp.beneficiary(db, merchant, body.beneficiary_id)).currency
    else:
        ccy_amount = ccy
    minor = mp.engine._minor(posting.parse_amount(body.amount), ccy_amount)
    p = await mp.quote(db, merchant, user_id, recipient_id=body.beneficiary_id, source_currency=ccy, amount=minor,
                       side=body.side, purpose=body.purpose)
    return mp.present(p, await db.get(PayoutRecipient, p.recipient_id))


class SubmitIn(CamelModel):
    pin: str | None = None
    confirm_duplicate: bool = False


@router.post("/merchants/{merchant_id}/global-payouts/{payout_id}/submit",
             dependencies=[Depends(rate_limit("payment", 30, 60))])
async def submit(merchant_id: str, payout_id: str, body: SubmitIn, user_id=Depends(get_current_user_id),
                 db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "finance")
    await pin_service.verify_pin(db, user_id, body.pin)
    p = await mp.submit(db, merchant, user_id, role, payout_id, confirm_duplicate=body.confirm_duplicate)
    return mp.present(p, await db.get(PayoutRecipient, p.recipient_id))


@router.post("/merchants/{merchant_id}/global-payouts/{payout_id}/approve",
             dependencies=[Depends(rate_limit("payment", 30, 60))])
async def approve(merchant_id: str, payout_id: str, body: SubmitIn, user_id=Depends(get_current_user_id),
                  db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "owner")
    await pin_service.verify_pin(db, user_id, body.pin)
    p = await mp.approve(db, merchant, user_id, payout_id)
    return mp.present(p, await db.get(PayoutRecipient, p.recipient_id))


class RejectIn(CamelModel):
    reason: str


@router.post("/merchants/{merchant_id}/global-payouts/{payout_id}/reject")
async def reject(merchant_id: str, payout_id: str, body: RejectIn, user_id=Depends(get_current_user_id),
                 db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "owner")
    p = await mp.reject(db, merchant, user_id, payout_id, body.reason)
    return mp.present(p, await db.get(PayoutRecipient, p.recipient_id))


@router.get("/merchants/{merchant_id}/global-payouts")
async def list_payouts(merchant_id: str, status: str | None = Query(default=None, max_length=20),
                       page: int = Query(default=1, ge=1), user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    stmt = select(Payout).where(Payout.merchant_id == merchant.id, Payout.status != "quoted")
    if status:
        stmt = stmt.where(Payout.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(Payout.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars().all()
    return {"items": [mp.present(p, await db.get(PayoutRecipient, p.recipient_id)) for p in rows],
            "total": total, "page": page, "pages": max(1, -(-total // 50))}


# ─── admin ──────────────────────────────────────────────────────────────────


@admin_router.get("/global-payouts")
async def admin_list(status: str | None = Query(default=None, max_length=20), page: int = Query(default=1, ge=1),
                     _ctx: AdminContext = Depends(require("transactions.view")), db: AsyncSession = Depends(get_db)) -> dict:
    stmt = select(Payout).where(Payout.merchant_id.is_not(None))
    if status:
        stmt = stmt.where(Payout.status == status)
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (await db.execute(stmt.order_by(Payout.created_at.desc()).offset((page - 1) * 50).limit(50))).scalars().all()
    items = []
    for p in rows:
        d = mp.present(p, await db.get(PayoutRecipient, p.recipient_id))
        m = await db.get(Merchant, p.merchant_id)
        d["merchant"] = {"id": str(m.id), "name": m.business_name, "country": m.country_code} if m else None
        items.append(d)
    return {"items": items, "total": total, "page": page, "pages": max(1, -(-total // 50)),
            "thresholds": await mp.review_thresholds()}


class ReviewIn(CamelModel):
    decision: str
    note: str | None = None


@admin_router.post("/global-payouts/{payout_id}/review")
async def admin_review(payout_id: str, body: ReviewIn, ctx: AdminContext = Depends(require("approvals.decide")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    admin_id = getattr(getattr(ctx, "admin", None), "id", None)
    p = await mp.admin_review(db, payout_id, decision=body.decision, note=body.note, admin_id=admin_id)
    return mp.present(p, await db.get(PayoutRecipient, p.recipient_id))


class ThresholdsIn(CamelModel):
    thresholds: dict[str, str]


@admin_router.put("/global-payouts/thresholds")
async def admin_thresholds(body: ThresholdsIn, _ctx: AdminContext = Depends(require("compliance.manage"))) -> dict:
    if not body.thresholds:
        raise ApiError("Give at least one currency")
    return await mp.set_review_thresholds(body.thresholds)


# ─── bulk payouts (payout batches) ──────────────────────────────────────────

from fastapi.responses import PlainTextResponse  # noqa: E402

from app.payouts import batches as pb  # noqa: E402


class BatchIn(CamelModel):
    name: str
    source_currency: str
    csv: str | None = None
    rows: list[dict] | None = None


class BatchSubmitIn(CamelModel):
    pin: str | None = None
    skip_invalid: bool = False


@router.get("/merchants/{merchant_id}/payout-batches/template.csv", response_class=PlainTextResponse)
async def batch_template(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)):
    await merchant_access(db, merchant_id, user_id, "finance")
    return PlainTextResponse(pb.TEMPLATE, media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="bukkapay-bulk-payouts-template.csv"'})


@router.post("/merchants/{merchant_id}/payout-batches", status_code=201,
             dependencies=[Depends(rate_limit("payout-batch", 20, 3600))])
async def create_batch(merchant_id: str, body: BatchIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """Upload (CSV text or JSON rows): every row is validated and shown; nothing is paid yet."""
    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    rows = pb.parse_csv(body.csv) if body.csv else [{k: str(v or "") for k, v in r.items()} for r in (body.rows or [])]
    batch = await pb.create(db, merchant, user_id, name=body.name, source_currency=body.source_currency, rows=rows)
    return await pb.present(db, batch, items=True)


@router.get("/merchants/{merchant_id}/payout-batches")
async def list_batches(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.payouts import PayoutBatch

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    rows = (await db.execute(select(PayoutBatch).where(PayoutBatch.merchant_id == merchant.id)
                             .order_by(PayoutBatch.created_at.desc()).limit(100))).scalars().all()
    return [await pb.present(db, b) for b in rows]


@router.get("/merchants/{merchant_id}/payout-batches/{batch_id}")
async def get_batch(merchant_id: str, batch_id: str, user_id=Depends(get_current_user_id),
                    db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "finance")
    batch = await pb.own(db, merchant, batch_id)
    return {**await pb.present(db, batch, items=True), "canApprove": role in mp.APPROVERS and batch.created_by != user_id}


@router.get("/merchants/{merchant_id}/payout-batches/{batch_id}/results.csv", response_class=PlainTextResponse)
async def batch_results(merchant_id: str, batch_id: str, user_id=Depends(get_current_user_id),
                        db: AsyncSession = Depends(get_db)):
    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    batch = await pb.own(db, merchant, batch_id)
    return PlainTextResponse(await pb.results_csv(db, batch), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="bulk-payout-{batch.id}.csv"'})


@router.post("/merchants/{merchant_id}/payout-batches/{batch_id}/submit",
             dependencies=[Depends(rate_limit("payment", 30, 60))])
async def submit_batch(merchant_id: str, batch_id: str, body: BatchSubmitIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "finance")
    await pin_service.verify_pin(db, user_id, body.pin)
    batch = await pb.submit(db, merchant, user_id, role, batch_id, skip_invalid=body.skip_invalid)
    return await pb.present(db, batch, items=True)


@router.post("/merchants/{merchant_id}/payout-batches/{batch_id}/approve",
             dependencies=[Depends(rate_limit("payment", 30, 60))])
async def approve_batch(merchant_id: str, batch_id: str, body: BatchSubmitIn, user_id=Depends(get_current_user_id),
                        db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "owner")
    await pin_service.verify_pin(db, user_id, body.pin)
    return await pb.present(db, await pb.approve(db, merchant, user_id, batch_id), items=True)


@router.post("/merchants/{merchant_id}/payout-batches/{batch_id}/reject")
async def reject_batch(merchant_id: str, batch_id: str, body: RejectIn, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "owner")
    return await pb.present(db, await pb.reject(db, merchant, user_id, batch_id, body.reason), items=True)


@router.post("/merchants/{merchant_id}/payout-batches/{batch_id}/cancel")
async def cancel_batch(merchant_id: str, batch_id: str, user_id=Depends(get_current_user_id),
                       db: AsyncSession = Depends(get_db)) -> dict:
    merchant, role = await merchant_access(db, merchant_id, user_id, "finance")
    return await pb.present(db, await pb.cancel(db, merchant, user_id, role, batch_id), items=True)


@admin_router.get("/global-payouts/batches")
async def admin_batches(status: str | None = Query(default=None, max_length=20),
                        _ctx: AdminContext = Depends(require("transactions.view")),
                        db: AsyncSession = Depends(get_db)) -> list[dict]:
    from app.models.payouts import PayoutBatch

    stmt = select(PayoutBatch)
    if status:
        stmt = stmt.where(PayoutBatch.status == status)
    out = []
    for b in (await db.execute(stmt.order_by(PayoutBatch.created_at.desc()).limit(200))).scalars():
        d = await pb.present(db, b)
        m = await db.get(Merchant, b.merchant_id)
        d["merchant"] = {"id": str(m.id), "name": m.business_name} if m else None
        out.append(d)
    return out
