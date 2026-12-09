"""Public side of merchant staff email invites (the person invited isn't signed in yet).

    GET  /api/public/staff-invites/{token}          business, role, whether the email already has an account
    POST /api/public/staff-invites/{token}/accept   password (+ name, terms for new accounts) → signed in, joined
"""
from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.merchants import staff_invites
from app.schemas.base import CamelModel
from app.schemas.user import UserLoginPayload
from app.services import auth_service

router = APIRouter(prefix="/api/public/staff-invites", tags=["staff-invites"])


@router.get("/{token}", dependencies=[Depends(rate_limit("staff-invite-view", 60, 900))])
async def view(token: str, db: AsyncSession = Depends(get_db)) -> dict:
    return await staff_invites.describe(db, token)


class AcceptIn(CamelModel):
    password: str = Field(min_length=1, max_length=200)
    name: str | None = Field(default=None, max_length=120)
    accept_terms: bool = False


@router.post("/{token}/accept", status_code=201, dependencies=[Depends(rate_limit("staff-invite-accept", 10, 900))])
async def accept(token: str, body: AcceptIn, db: AsyncSession = Depends(get_db)) -> dict:
    user, staff, merchant = await staff_invites.accept(db, token, password=body.password, name=body.name,
                                                       accept_terms=body.accept_terms)
    session, _ = await auth_service.create_session_for_user(db, user.id)
    return {"token": session, "user": UserLoginPayload.model_validate(user).model_dump(by_alias=True, mode="json"),
            "merchantId": str(merchant.id), "businessName": merchant.business_name,
            "role": str(staff.role.value if hasattr(staff.role, "value") else staff.role)}
