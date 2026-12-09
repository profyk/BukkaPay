"""Admin → Security Centre: what's happening (events, top IPs), who's blocked, block / lift."""
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.core.errors import ApiError
from app.db.deps import get_db
from app.models.security import IpBlock, SecurityEvent
from app.schemas.base import CamelModel
from app.security import service as security

router = APIRouter(tags=["admin-security"])


def _event(e: SecurityEvent) -> dict:
    return {"id": str(e.id), "at": e.created_at.isoformat(), "kind": e.kind, "severity": e.severity, "ip": e.ip,
            "userId": str(e.user_id) if e.user_id else None, "method": e.method, "path": e.path, "status": e.status,
            "userAgent": e.user_agent, "detail": e.detail or {}}


def _block(b: IpBlock) -> dict:
    now = datetime.now(UTC)
    active = b.lifted_at is None and (b.expires_at is None or b.expires_at > now)
    return {"id": str(b.id), "cidr": b.cidr, "source": b.source, "reason": b.reason, "createdAt": b.created_at.isoformat(),
            "expiresAt": b.expires_at.isoformat() if b.expires_at else None, "createdBy": b.created_by,
            "liftedAt": b.lifted_at.isoformat() if b.lifted_at else None, "liftedBy": b.lifted_by, "active": active}


@router.get("/security/summary")
async def summary(hours: int = Query(default=24, ge=1, le=720), _=Depends(require("security.view")),
                  db: AsyncSession = Depends(get_db)) -> dict:
    return await security.summary(db, hours)


@router.get("/security/events")
async def events(kind: str | None = None, ip: str | None = None, severity: str | None = None,
                 limit: int = Query(default=200, ge=1, le=1000), _=Depends(require("security.view")),
                 db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(SecurityEvent)
    if kind:
        stmt = stmt.where(SecurityEvent.kind == kind)
    if ip:
        stmt = stmt.where(SecurityEvent.ip == ip.strip())
    if severity:
        stmt = stmt.where(SecurityEvent.severity == severity)
    return [_event(e) for e in (await db.execute(stmt.order_by(SecurityEvent.created_at.desc()).limit(limit))).scalars()]


@router.get("/security/blocks")
async def blocks(active: bool = True, _=Depends(require("security.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    stmt = select(IpBlock).order_by(IpBlock.created_at.desc()).limit(500)
    rows = [_block(b) for b in (await db.execute(stmt)).scalars()]
    return [r for r in rows if r["active"]] if active else rows


class BlockIn(CamelModel):
    ip: str
    reason: str = Field(min_length=5, max_length=500)
    hours: int | None = Field(default=24, ge=1, le=24 * 365)  # None = until lifted


@router.post("/security/blocks", status_code=201)
async def block(body: BlockIn, ctx: AdminContext = Depends(require("security.manage")),
                db: AsyncSession = Depends(get_db)) -> dict:
    net = security.parse_net(body.ip)
    if net.num_addresses > 65536:
        raise ApiError("That network is too large to block at once (max /16)")
    me = security.current_ip.get()  # never let an admin block their own connection
    if me and me != "unknown":
        import ipaddress

        if ipaddress.ip_address(me) in net:
            raise ApiError("That would block your own connection. Use another network to block this one.")
    who = ctx.admin.email if ctx.admin else "master_key"
    b = IpBlock(cidr=str(net), source="manual", reason=body.reason.strip(), created_by=who,
                expires_at=datetime.now(UTC) + timedelta(hours=body.hours) if body.hours else None)
    db.add(b)
    await db.flush()
    security.invalidate()
    await security.record("ip_blocked_manual", severity="medium", ip=str(net.network_address),
                          detail={"cidr": str(net), "by": who, "hours": body.hours, "reason": body.reason.strip()})
    return _block(b)


@router.post("/security/blocks/{block_id}/lift")
async def lift(block_id: str, ctx: AdminContext = Depends(require("security.manage")),
               db: AsyncSession = Depends(get_db)) -> dict:
    import uuid

    try:
        b = await db.get(IpBlock, uuid.UUID(block_id), with_for_update=True)
    except ValueError:
        b = None
    if b is None:
        raise ApiError("Block not found", status_code=404)
    if b.lifted_at is not None:
        return _block(b)
    who = ctx.admin.email if ctx.admin else "master_key"
    await security.lift(db, b, by=who)
    await db.flush()
    await security.record("ip_unblocked", severity="medium", detail={"cidr": b.cidr, "by": who})
    return _block(b)
