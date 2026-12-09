from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.client_ip import client_ip as _client_ip
from app.core.errors import ApiError
from app.db.deps import get_db
from app.schemas.admin import (
    AdminUserDetailResponse,
    AdminUserRow,
    BroadcastRequest,
    BroadcastResponse,
    FreezeUserRequest,
    KycListResponse,
    KycRejectRequest,
    NotifyUserRequest,
    UpdateUserRequest,
    UsersListResponse,
    VerifyUserRequest,
)
from app.schemas.base import CamelModel
from app.services import admin_user_service as svc

router = APIRouter(tags=["admin-users"])

NO_ADMIN_CHANGE = ("Admins can't change a customer's email or mobile number. Open a change request instead: "
                   "the customer confirms it with codes sent to their current and new contact.")
NO_ADMIN_VERIFY = "Only the customer can confirm their email, with the code we send to it."


def _user_row(user, status: str | None = None) -> AdminUserRow:
    row = AdminUserRow.model_validate(user)
    row.status = status if status is not None else ("frozen" if user.frozen else "active")
    return row


@router.get("/users")
async def list_users(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=100),
    q: str | None = Query(default=None, max_length=120), frozen: bool | None = Query(default=None),
    account_type: str | None = Query(default=None, alias="accountType"),
    kyc: str | None = Query(default=None), country: str | None = Query(default=None, max_length=2),
    sort: str = Query(default="newest"),
    _ctx: AdminContext = Depends(require("users.view")), db: AsyncSession = Depends(get_db),
) -> UsersListResponse:
    from app.governance import scope

    users, total = await svc.list_users(db, page=page, limit=limit, q=q, frozen=frozen,
                                        countries=scope.countries(_ctx), account_type=account_type, kyc=kyc,
                                        country=country, sort=sort)
    return UsersListResponse.model_validate({
        "users": [_user_row(u) for u in users],
        "pagination": {"page": page, "limit": limit, "total": total, "pages": -(-total // limit)},
    })


@router.get("/users/{user_id}")
async def get_user(
    user_id: str, _ctx: AdminContext = Depends(require("users.view")), db: AsyncSession = Depends(get_db)
) -> AdminUserDetailResponse:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    from app.governance import scope

    scope.require(_ctx, user.residence_country)
    detail = await svc.get_user_detail(db, user)
    detail["user"] = _user_row(user)
    return AdminUserDetailResponse.model_validate(detail)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: str, body: UpdateUserRequest, _ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db)
) -> AdminUserRow:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    from app.governance import scope

    scope.require(_ctx, user.residence_country)
    # Admins never change a customer's email or mobile number, and never confirm one: only the
    # customer can, with codes sent to the current and the new contact (app.services.contact_change).
    if (body.email is not None and body.email.strip().lower() != (user.email or "").lower()) or (
            body.phone is not None and body.phone.strip() and body.phone.strip() != (user.phone or "")):
        raise ApiError(NO_ADMIN_CHANGE, status_code=403)
    if body.verified is True and not user.verified:
        raise ApiError(NO_ADMIN_VERIFY, status_code=403)
    updated = await svc.update_user(db, user, name=body.name, email=None, phone=None, verified=body.verified)
    return _user_row(updated)


@router.post("/users/{user_id}/phone/release")
async def release_phone(
    user_id: str, ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db),
) -> dict:
    """A recycled SIM: the number stops counting as verified on this account."""
    from app.governance import scope
    from app.services import contact_change

    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    scope.require(ctx, user.residence_country)
    await contact_change.admin_release_phone(db, user)
    return {"success": True, "user": _user_row(user).model_dump(by_alias=True, mode="json")}


@router.patch("/users/{user_id}/freeze")
async def freeze_user(
    user_id: str, body: FreezeUserRequest, ctx: AdminContext = Depends(require("users.freeze")),
    db: AsyncSession = Depends(get_db)
) -> dict:
    """Freezing is immediate; unfreezing is maker-checker (approval request)."""
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    frozen = body.frozen is not False
    if not frozen and user.frozen:
        from app.governance import approvals

        req = await approvals.request(db, ctx, action="user.unfreeze", payload={"user_id": str(user.id)},
                                      reason="Unfreeze requested from the users screen")
        return {"success": True, "pendingApproval": True, "approvalId": str(req.id), "frozen": True}
    updated = await svc.set_frozen(db, user, frozen)
    return {"success": True, "frozen": frozen, "user": _user_row(updated).model_dump(by_alias=True, mode="json")}


@router.patch("/users/{user_id}/verify")
async def verify_user(
    user_id: str, body: VerifyUserRequest, _ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    verified = body.verified is not False
    if verified and not user.verified:
        raise ApiError(NO_ADMIN_VERIFY, status_code=403)
    updated = await svc.set_verified(db, user, verified)
    return {"success": True, "verified": verified, "user": _user_row(updated).model_dump(by_alias=True, mode="json")}


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: str, _ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    username = user.username
    await svc.delete_user(db, user)
    return {"success": True, "message": f"User {username} deleted"}


@router.post("/users/{user_id}/notify", status_code=201)
async def notify_user(
    user_id: str, body: NotifyUserRequest, _ctx: AdminContext = Depends(require("support.manage")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    await svc.notify_user(db, user, type=body.type, title=body.title, message=body.message)
    return {"success": True}


@router.post("/broadcast")
async def broadcast(
    body: BroadcastRequest, _ctx: AdminContext = Depends(require("broadcast.send")), db: AsyncSession = Depends(get_db)
) -> BroadcastResponse:
    sent = await svc.broadcast(db, type=body.type, title=body.title, message=body.message)
    return BroadcastResponse.model_validate({"success": True, "sent": sent})


@router.get("/kyc")
async def list_kyc(
    page: int = Query(default=1, ge=1), limit: int = Query(default=50, ge=1, le=100),
    _ctx: AdminContext = Depends(require("kyc.view")), db: AsyncSession = Depends(get_db),
) -> KycListResponse:
    from app.governance import scope

    rows, total = await svc.list_kyc(db, page=page, limit=limit, countries=scope.countries(_ctx))
    return KycListResponse.model_validate({
        "kyc": rows, "pagination": {"page": page, "limit": limit, "total": total, "pages": -(-total // limit)},
    })


@router.post("/kyc/{user_id}/approve")
async def approve_kyc(
    user_id: str, _ctx: AdminContext = Depends(require("kyc.review")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    updated = await svc.approve_kyc(db, user)
    from app.kyc import records
    from app.models.enums import KycStatus

    if updated.kyc_status == KycStatus.APPROVED:
        await records.record_decision(db, user.id, status="approved", by=_admin_id(_ctx))
    return {"success": True, "user": _user_row(updated).model_dump(by_alias=True, mode="json")}


@router.post("/kyc/{user_id}/reject")
async def reject_kyc(
    user_id: str, body: KycRejectRequest, _ctx: AdminContext = Depends(require("kyc.review")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    reason = await svc.reject_kyc(db, user, body.reason)
    from app.kyc import records

    await records.record_decision(db, user.id, status="rejected", by=_admin_id(_ctx), reason=reason)
    return {"success": True, "reason": reason}


def _admin_id(ctx: AdminContext) -> str:
    return str(ctx.admin.id) if ctx.admin is not None else "master-key"


class KycViewIn(CamelModel):
    reason: str | None = None


@router.post("/kyc/documents/{document_id}/view")
async def view_kyc_document(document_id: str, body: KycViewIn, ctx: AdminContext = Depends(require("kyc.view")),
                            db: AsyncSession = Depends(get_db)) -> dict:
    """A 2-minute signed link to one identity image. Every opening is logged (who, when, why)."""
    from app.kyc import records

    url = await records.open_document(db, document_id, admin_id=_admin_id(ctx), ip=ctx.ip, reason=body.reason)
    return {"url": url, "expiresIn": records.SIGNED_LINK_SECONDS}


class LegalHoldIn(CamelModel):
    hold: bool
    reason: str


@router.post("/kyc/submissions/{submission_id}/legal-hold")
async def kyc_legal_hold(submission_id: str, body: LegalHoldIn, ctx: AdminContext = Depends(require("compliance.manage")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    """Keep an identity record beyond its retention period (an FIC request, an investigation, litigation)."""
    from app.kyc import records

    try:
        sub = await records.set_legal_hold(db, submission_id, hold=body.hold, reason=body.reason,
                                           admin_id=_admin_id(ctx), ip=ctx.ip)
    except ValueError as e:
        raise ApiError("Record not found", status_code=404) from e
    return {"id": str(sub.id), "legalHold": sub.legal_hold}


@router.get("/kyc/{user_id}/access-log")
async def kyc_access_log(user_id: str, _ctx: AdminContext = Depends(require("compliance.view")),
                         db: AsyncSession = Depends(get_db)) -> list[dict]:
    import uuid as _uuid

    from app.kyc import records

    try:
        uid = _uuid.UUID(user_id)
    except ValueError as e:
        raise ApiError("User not found", status_code=404) from e
    return await records.access_log(db, uid)


# ─── Contact changes: admins facilitate, they never change ───────────────────


class AdminContactChangeRequest(CamelModel):
    kind: str
    old_value: str | None = None  # the customer's CURRENT email / number, as they tell you
    new_value: str
    note: str | None = None  # e.g. the support ticket


class ResendRequest(CamelModel):
    side: str


class CancelRequest(CamelModel):
    reason: str | None = None


@router.get("/contact-changes")
async def list_contact_changes(
    user_id: str | None = Query(default=None, alias="userId", max_length=40),
    status: str | None = Query(default=None, max_length=12), page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    _ctx: AdminContext = Depends(require("users.view")), db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services import contact_change

    return await contact_change.list_requests(db, user_id=user_id, status=status, page=page, limit=limit)


@router.post("/users/{user_id}/contact-change", status_code=201)
async def open_contact_change(
    user_id: str, body: AdminContactChangeRequest, request: Request,
    ctx: AdminContext = Depends(require("users.manage")), db: AsyncSession = Depends(get_db),
) -> dict:
    """Open a change request on the customer's behalf. Codes go to the customer's
    current and new contact; the customer finishes it in the app with both codes
    and their password/PIN. The admin never sees a code and can't finish it."""
    from app.governance import scope
    from app.services import contact_change

    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    scope.require(ctx, user.residence_country)
    admin_id = getattr(getattr(ctx, "admin", None), "id", None)
    req = await contact_change.start(db, user, kind=body.kind, old_value=body.old_value, new_value=body.new_value,
                                     initiated_by="admin", admin_id=admin_id, admin_note=body.note,
                                     ip=_client_ip(request),
                                     user_agent=request.headers.get("user-agent"))
    from app.models.enums import NotificationType
    from app.services import notification_service

    what = "email address" if body.kind == "email" else "mobile number"
    await notification_service.create_notification(
        db, user.id, NotificationType.INFO, f"Finish changing your {what}",
        "BukkaPay support started this for you. Open Profile and enter the two codes we sent. "
        "If you didn't ask for it, cancel it there.")
    return contact_change.present(req, admin=True)


async def _admin_request(db: AsyncSession, ctx: AdminContext, request_id: str):
    import uuid as _uuid

    from app.governance import scope
    from app.models.contact_change import ContactChangeRequest

    try:
        rid = _uuid.UUID(request_id)
    except ValueError:
        raise ApiError("Request not found", status_code=404) from None
    req = await db.get(ContactChangeRequest, rid)
    if req is None:
        raise ApiError("Request not found", status_code=404)
    user = await svc.get_user(db, str(req.user_id))
    scope.require(ctx, user.residence_country if user else None)
    return req


@router.post("/contact-changes/{request_id}/resend")
async def resend_contact_change(
    request_id: str, body: ResendRequest, ctx: AdminContext = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services import contact_change

    return await contact_change.resend(db, await _admin_request(db, ctx, request_id), body.side)


@router.post("/contact-changes/{request_id}/cancel")
async def cancel_contact_change(
    request_id: str, body: CancelRequest, ctx: AdminContext = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services import contact_change

    req = await _admin_request(db, ctx, request_id)
    await contact_change.cancel(db, req, by="admin", reason=body.reason)
    return contact_change.present(req, admin=True)
