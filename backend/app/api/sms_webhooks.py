"""BulkSMS webhooks: delivery reports for texts we sent and replies to our
reply number, at the URL set in BulkSMS → Settings → Webhooks:

    POST {API_BASE_URL}/api/webhooks/bulksms/{BULKSMS_WEBHOOK_SECRET}

BulkSMS doesn't sign webhooks, so the secret in the path is what proves the
call came from the URL we gave BulkSMS. A wrong secret gets 404 (nothing to
probe). Bodies are a JSON array of message objects (app.sms.service).
"""
import hmac
import json

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.deps import get_db
from app.sms import service as sms

router = APIRouter(tags=["sms-webhooks"])


@router.post("/api/webhooks/bulksms/{secret}")
async def bulksms_webhook(secret: str, request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    expected = get_settings().bulksms_webhook_secret
    if not expected or not hmac.compare_digest(secret.encode(), expected.encode()):
        raise ApiError("Not found", status_code=404)
    raw = await request.body()
    if len(raw) > 1_000_000:
        raise ApiError("Too large", status_code=413)
    try:
        payload = json.loads(raw or b"[]")
    except ValueError as e:
        raise ApiError("Invalid JSON") from e
    result = await sms.handle_webhook(db, payload)
    return {"success": True, **result}
