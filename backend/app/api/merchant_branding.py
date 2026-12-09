"""Merchant branding: logo, brand colour and tagline (merchant dashboard → Settings → Brand).

The logo is checked (PNG / JPEG / WebP by its bytes, at most 1 MB), stored with the business and served publicly at
/api/public/merchants/{id}/logo (cacheable; the URL carries a version so a new logo shows at once). Every business
can have a logo. Brand colour and tagline appear on checkout pages when the plan includes `custom_branding`.
"""
import base64
import binascii
import hashlib
import re

from fastapi import APIRouter, Depends, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.api.upload import _matches
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.models.merchant import Merchant, MerchantLogo
from app.schemas.base import CamelModel

router = APIRouter(prefix="/api", tags=["merchant-branding"])

MAX_LOGO_BYTES = 1024 * 1024
LOGO_TYPES = {"image/png", "image/jpeg", "image/webp"}
HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


async def _branding_allowed(db: AsyncSession, merchant: Merchant) -> bool:
    from app.plans import service as plans

    limits = await plans.limits_for(db, merchant)
    return True if not limits else bool(limits.get("custom_branding"))  # no published plan → nothing is locked


async def view(db: AsyncSession, merchant: Merchant) -> dict:
    return {"logoUrl": merchant.business_logo, "brandColor": merchant.brand_color, "tagline": merchant.brand_tagline,
            "customBrandingAllowed": await _branding_allowed(db, merchant)}


@router.get("/merchants/{merchant_id}/branding")
async def get_branding(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "view")
    return await view(db, merchant)


class LogoIn(CamelModel):
    base64: str = Field(min_length=10, max_length=int(MAX_LOGO_BYTES * 1.4))
    mime_type: str


@router.post("/merchants/{merchant_id}/branding/logo", dependencies=[Depends(rate_limit("brand-logo", 20, 3600))])
async def upload_logo(merchant_id: str, body: LogoIn, user_id=Depends(get_current_user_id),
                      db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    if body.mime_type not in LOGO_TYPES:
        raise ApiError("Upload a PNG, JPEG or WebP image")
    raw = body.base64.split(",", 1)[-1]  # accept a data: URL too
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError("The image isn't valid base64") from None
    if len(data) > MAX_LOGO_BYTES:
        raise ApiError("Logos must be 1 MB or smaller")
    if not _matches(body.mime_type, data):
        raise ApiError("The file's contents don't match its type. Upload a real PNG, JPEG or WebP image.")
    logo = await db.get(MerchantLogo, merchant.id)
    if logo is None:
        db.add(MerchantLogo(merchant_id=merchant.id, image=data, mime=body.mime_type))
    else:
        logo.image, logo.mime = data, body.mime_type
    version = hashlib.sha256(data).hexdigest()[:12]
    merchant.business_logo = f"{get_settings().api_base_url.rstrip('/')}/api/public/merchants/{merchant.id}/logo?v={version}"
    await db.flush()
    return await view(db, merchant)


@router.delete("/merchants/{merchant_id}/branding/logo")
async def remove_logo(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    logo = await db.get(MerchantLogo, merchant.id)
    if logo is not None:
        await db.delete(logo)
    merchant.business_logo = None
    await db.flush()
    return await view(db, merchant)


class BrandIn(CamelModel):
    brand_color: str | None = None
    tagline: str | None = Field(default=None, max_length=120)


@router.patch("/merchants/{merchant_id}/branding")
async def update_branding(merchant_id: str, body: BrandIn, user_id=Depends(get_current_user_id),
                          db: AsyncSession = Depends(get_db)) -> dict:
    merchant, _ = await merchant_access(db, merchant_id, user_id, "settings")
    fields = body.model_dump(exclude_unset=True)
    if fields and not await _branding_allowed(db, merchant):
        raise ApiError("Brand colours and taglines on checkout are part of plans with custom branding. "
                       "Upgrade in Plan & billing.", status_code=403)
    if "brand_color" in fields:
        color = (body.brand_color or "").strip()
        if color and not HEX.match(color):
            raise ApiError("Use a colour like #7C3AED")
        merchant.brand_color = color.upper() or None
    if "tagline" in fields:
        merchant.brand_tagline = (body.tagline or "").strip() or None
    await db.flush()
    return await view(db, merchant)


@router.get("/public/merchants/{merchant_id}/logo", dependencies=[Depends(rate_limit("public-logo", 600, 60))])
async def public_logo(merchant_id: str, db: AsyncSession = Depends(get_db)) -> Response:
    import uuid

    try:
        mid = uuid.UUID(merchant_id)
    except ValueError:
        raise ApiError("Logo not found", status_code=404) from None
    logo = await db.get(MerchantLogo, mid)
    if logo is None or logo.mime not in LOGO_TYPES:
        raise ApiError("Logo not found", status_code=404)
    return Response(content=logo.image, media_type=logo.mime, headers={
        "Cache-Control": "public, max-age=86400, immutable", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'"})
