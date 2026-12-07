"""POPIA consent log (consent_records): what each customer agreed to, which version of the notice, when."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.trade_compliance import ConsentRecord


async def _version(db: AsyncSession, slug: str) -> str:
    from app.models.legal import LegalDocument

    doc = await db.get(LegalDocument, slug)
    return f"v{doc.published_version}" if doc is not None and doc.published_version else "template"


async def record(db: AsyncSession, user_id: uuid.UUID, kind: str, *, version: str | None = None,
                 channel: str = "app") -> ConsentRecord:
    slug = {"privacy_policy": "privacy-policy", "terms": "terms"}.get(kind)
    rec = ConsentRecord(user_id=user_id, kind=kind, channel=channel[:12], accepted_at=datetime.now(UTC),
                        version=(version or (await _version(db, slug) if slug else "current"))[:40])
    db.add(rec)
    await db.flush()
    return rec


async def at_signup(db: AsyncSession, user_id: uuid.UUID, *, channel: str = "app") -> None:
    for kind in ("terms", "privacy_policy"):
        await record(db, user_id, kind, channel=channel)
