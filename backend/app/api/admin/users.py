from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.errors import ApiError
from app.db.deps import get_db
from app.schemas.admin import (
    AdminUserDetailResponse,
    AdminUserRow,
    BroadcastRequest,
    BroadcastResponse,
    ChangeContactRequest,
    FreezeUserRequest,
    KycListResponse,
    KycRejectRequest,
    NotifyUserRequest,
    UpdateUserRequest,
    UsersListResponse,
    VerifyUserRequest,
)
from app.services import admin_user_service as svc

router = APIRouter(tags=["admin-users"])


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
    # Email and mobile number change only through /contact: danger code, reason, notices, re-confirmation.
    if (body.email is not None and body.email.strip().lower() != (user.email or "").lower()) or (
            body.phone is not None and body.phone.strip() and body.phone.strip() != (user.phone or "")):
        raise ApiError("Change the email or mobile number with “Change email / number” (it needs your danger code).",
                       status_code=409)
    updated = await svc.update_user(db, user, name=body.name, email=None, phone=None, verified=body.verified)
    return _user_row(updated)


@router.patch("/users/{user_id}/contact")
async def change_contact(
    user_id: str, body: ChangeContactRequest, ctx: AdminContext = Depends(require("users.manage")),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """New email / mobile number for a customer who lost access. Each starts
    unconfirmed (code at next sign-in / texted code) and the old one is told.
    Danger code + reason (app.governance.danger)."""
    from app.governance import scope
    from app.services import contact_change

    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    scope.require(ctx, user.residence_country)
    changed = await contact_change.admin_change_contact(db, user, email=body.email, phone=body.phone)
    return {"success": True, "changed": list(changed), "user": _user_row(user).model_dump(by_alias=True, mode="json")}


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
    return {"success": True, "user": _user_row(updated).model_dump(by_alias=True, mode="json")}


@router.post("/kyc/{user_id}/reject")
async def reject_kyc(
    user_id: str, body: KycRejectRequest, _ctx: AdminContext = Depends(require("kyc.review")), db: AsyncSession = Depends(get_db)
) -> dict:
    user = await svc.get_user(db, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    reason = await svc.reject_kyc(db, user, body.reason)
    return {"success": True, "reason": reason}
