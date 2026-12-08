"""Sandbox-only helpers (ENV=sandbox). Every route answers 404 anywhere else, production included.

    GET  /api/sandbox                         what's different in the sandbox (codes, test money)
    POST /api/sandbox/merchants/{id}/verify   the owner marks their test business verified (no documents)
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.core import sandbox
from app.core.errors import ApiError
from app.db.deps import get_db

router = APIRouter(tags=["sandbox"])


def _only_in_sandbox() -> None:
    if not sandbox.enabled():
        raise ApiError("Not found", status_code=404)


@router.get("/api/sandbox", dependencies=[Depends(_only_in_sandbox)])
async def info() -> dict:
    return {
        "sandbox": True,
        "code": sandbox.CODE,
        "notes": [
            "Test money only: nothing here reaches a bank, card network or mobile-money operator.",
            f"Email and SMS codes are not sent: use {sandbox.CODE}.",
            "Add test money with a top-up, then 'Simulate paid'.",
            "Business owners can verify their test business instantly; POS Connect is approved at once.",
            "Don't upload real identity documents or personal data.",
        ],
    }


@router.post("/api/sandbox/merchants/{merchant_id}/verify", dependencies=[Depends(_only_in_sandbox)])
async def verify_business(merchant_id: str, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "owner")
    now = datetime.now(UTC)
    merchant.kyb_status = "approved"
    merchant.verification_tier = "business"
    merchant.kyb_submitted_at = merchant.kyb_submitted_at or now
    merchant.kyb_reviewed_at = now
    merchant.kyb_rejection_reason = None
    merchant.kyb_details = {**(merchant.kyb_details or {}), "sandbox": True}
    await db.flush()
    return {"id": str(merchant.id), "kybStatus": merchant.kyb_status, "verificationTier": merchant.verification_tier}
