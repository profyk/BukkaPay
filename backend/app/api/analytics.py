"""Analytics for customers (BukkaPay app) and merchants (merchant dashboard)."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import service
from app.api.deps import get_current_user_id
from app.api.merchant_platform import merchant_access
from app.core.errors import ApiError
from app.db.deps import get_db
from app.models.user import User

router = APIRouter(prefix="/api", tags=["analytics"])


@router.get("/analytics")
async def my_analytics(days: int = Query(default=30, ge=7, le=365), currency: str | None = Query(default=None),
                       user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)):
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("Not found", status_code=404)
    return await service.customer(db, user, days=days, currency=currency)


@router.get("/merchants/{merchant_id}/insights")
async def merchant_analytics(merchant_id: str, days: int = Query(default=30, ge=7, le=365),
                             user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)):
    merchant, _ = await merchant_access(db, merchant_id, user_id, "view")
    return await service.merchant(db, merchant, days=days)


@router.get("/merchants/{merchant_id}/money-health")
async def merchant_money_health(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)):
    """Money health and advice from the business's own numbers; advanced tools follow the plan (advanced_insights)."""
    from app.merchants import health

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    return await health.report(db, merchant)


@router.get("/merchants/{merchant_id}/bukkapay-invoices")
async def bukkapay_invoices(merchant_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)):
    """BukkaPay's invoices to this business: plan charges and monthly fee statements."""
    from app.merchants import statements

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    return [d.as_dict() for d in await statements.all_invoices(db, merchant)]


@router.get("/merchants/{merchant_id}/bukkapay-invoices/{number}/pdf")
async def bukkapay_invoice_pdf(merchant_id: str, number: str, user_id=Depends(get_current_user_id),
                               db: AsyncSession = Depends(get_db)):
    from fastapi import Response

    from app.merchants import statements
    from app.models.user import User as _User

    merchant, _ = await merchant_access(db, merchant_id, user_id, "finance")
    inv = await statements.find(db, merchant, number)
    if inv is None:
        raise ApiError("Invoice not found", status_code=404)
    owner = await db.get(_User, merchant.user_id)
    pdf = statements.render_pdf(merchant, inv, owner_email=owner.email if owner else None)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{inv.number}.pdf"', "Cache-Control": "no-store"})
