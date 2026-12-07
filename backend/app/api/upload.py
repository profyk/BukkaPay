"""Document & image uploads → Supabase Storage (private `documents` bucket).

Returns a private reference (``storage://documents/<path>``), never a public
URL; admins view files through short-lived signed URLs
(``GET /api/admin/files/signed-url``). Without Supabase configured,
development falls back to an inline data URI (clearly labelled); production
refuses rather than silently not storing KYC/KYB evidence.
"""

import base64
import binascii
import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.integrations import supabase_client
from app.schemas.notification import UploadRequest, UploadResponse

router = APIRouter(prefix="/api", tags=["upload"])

ALLOWED = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "application/pdf": "pdf"}
MAX_BYTES = 10 * 1024 * 1024
BUCKET = "documents"


def _matches(mime: str, data: bytes) -> bool:
    """The bytes really are the declared type (magic numbers): a script or HTML page renamed .png is refused."""
    if mime == "image/jpeg":
        return data[:3] == bytes.fromhex("ffd8ff")
    if mime == "image/png":
        return data[:8] == bytes.fromhex("89504e470d0a1a0a")
    if mime == "image/webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime == "application/pdf":
        return data[:5] == b"%PDF-"
    return False


@router.post("/upload", dependencies=[Depends(rate_limit("upload", 30, 3600))])
async def upload(body: UploadRequest, user_id=Depends(get_current_user_id),
                 db: AsyncSession = Depends(get_db)) -> UploadResponse:
    if not body.base64 or not body.mime_type:
        raise ApiError("base64 and mimeType are required")
    if body.mime_type not in ALLOWED:
        raise ApiError("Only JPEG, PNG, WebP images and PDF documents are accepted")
    raw = body.base64.split(",", 1)[1] if body.base64.startswith("data:") else body.base64
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as e:
        raise ApiError("File is not valid base64") from e
    if len(data) > MAX_BYTES:
        raise ApiError("Files must be 10 MB or smaller")
    if not _matches(body.mime_type, data):
        raise ApiError("The file's contents don't match its type. Upload a real JPEG, PNG, WebP or PDF.")

    purpose = (body.purpose or "other").lower()
    if purpose not in ("kyc", "kyb", "avatar", "invoice", "trade", "other"):
        purpose = "other"
    if supabase_client.is_storage_configured():
        path = f"{purpose}/{user_id}/{uuid.uuid4().hex}.{ALLOWED[body.mime_type]}"
        await supabase_client.upload_to_storage(BUCKET, path, data, content_type=body.mime_type)
        url = f"storage://{BUCKET}/{path}"
    elif not get_settings().is_production:
        url = f"data:{body.mime_type};base64,{raw}"  # development only — not persisted to storage
    else:
        raise ApiError("File storage is not configured", status_code=503)
    if purpose == "kyc":
        if not body.mime_type.startswith("image/"):
            raise ApiError("Identity photos must be images (JPEG, PNG or WebP)")
        # Identity evidence: recorded with its fingerprint, under the FICA/POPIA rules (app.kyc.records).
        from app.kyc import records

        await records.record_upload(db, user_id=user_id, storage_ref=url, data=data, mime_type=body.mime_type)
    document_id = None
    if purpose == "trade":
        # Trade evidence (invoices, customs, SARS, CIPC, source of funds): recorded with its fingerprint.
        from app.trade_compliance import documents as trade_documents

        document_id = str((await trade_documents.record_upload(db, user_id=user_id, storage_ref=url, data=data,
                                                               mime_type=body.mime_type)).id)
    return UploadResponse.model_validate({"url": url, "filename": body.filename or "file", "mimeType": body.mime_type,
                                          "documentId": document_id})
