"""Trade documents (trade_documents): uploaded through /api/upload with purpose "trade" (private bucket,
storage://documents/trade/<user>/…), recorded with their SHA-256, then classified and attached by the customer.
Customs documents for advance import payments are created as "awaiting" with a due date (app.trade_compliance.customs)."""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.trade_compliance import DOC_KINDS, TradeDocument, TradePayment

TRANSPORT = ("bill_of_lading", "airway_bill")


async def record_upload(db: AsyncSession, *, user_id: uuid.UUID, storage_ref: str, data: bytes,
                        mime_type: str) -> TradeDocument:
    doc = TradeDocument(user_id=user_id, storage_ref=storage_ref, sha256=hashlib.sha256(data).hexdigest(),
                        mime_type=mime_type[:40], size_bytes=len(data), status="uploaded")
    db.add(doc)
    await db.flush()
    return doc


async def own(db: AsyncSession, user_id: uuid.UUID, doc_id: str) -> TradeDocument:
    try:
        doc = await db.get(TradeDocument, uuid.UUID(doc_id), with_for_update=True)
    except ValueError:
        doc = None
    if doc is None or doc.user_id != user_id:
        raise ApiError("Document not found", status_code=404)
    return doc


async def classify(db: AsyncSession, user_id: uuid.UUID, doc_id: str, *, kind: str, reference: str | None,
                   trade_payment_id: str | None) -> TradeDocument:
    """Say what an uploaded file is (and its number), optionally attaching it to one of your trade payments. A
    customs document fulfils the awaited one of the same payment."""
    doc = await own(db, user_id, doc_id)
    if kind not in DOC_KINDS:
        raise ApiError("Unknown document type")
    if doc.storage_ref is None:
        raise ApiError("Upload the file first", status_code=409)
    doc.kind, doc.reference = kind, (reference or "").strip()[:80] or doc.reference
    if trade_payment_id:
        try:
            tp = await db.get(TradePayment, uuid.UUID(trade_payment_id), with_for_update=True)
        except ValueError:
            tp = None
        if tp is None or tp.payer_user_id != user_id:
            raise ApiError("Trade payment not found", status_code=404)
        doc.trade_payment_id = tp.id
        if kind in ("commercial_invoice", "proforma_invoice") and doc.reference:
            tp.invoice_ref = tp.invoice_ref or doc.reference
        await _fulfil_customs(db, tp, doc)
    await db.flush()
    return doc


async def _fulfil_customs(db: AsyncSession, tp: TradePayment, doc: TradeDocument) -> None:
    if doc.kind not in (*TRANSPORT, "sars_sad500"):
        return
    awaited = (await db.execute(select(TradeDocument).where(
        TradeDocument.trade_payment_id == tp.id, TradeDocument.status.in_(("awaiting", "overdue"))))).scalars().all()
    now = datetime.now(UTC)
    for a in awaited:
        if (a.kind == "sars_sad500" and doc.kind == "sars_sad500") or (a.kind in TRANSPORT and doc.kind in TRANSPORT):
            a.status, a.received_at, a.notes = "received", now, f"Fulfilled by document {doc.id}"
    doc.status, doc.received_at = "received", now
    await db.flush()
    left = (await db.execute(select(TradeDocument.id).where(
        TradeDocument.trade_payment_id == tp.id, TradeDocument.status.in_(("awaiting", "overdue"))))).first()
    if left is None and tp.customs_status in ("awaiting", "overdue"):
        tp.customs_status = "received"


async def for_payment(db: AsyncSession, tp_id: uuid.UUID) -> list[TradeDocument]:
    return list((await db.execute(select(TradeDocument).where(TradeDocument.trade_payment_id == tp_id)
                                  .order_by(TradeDocument.created_at))).scalars())


async def mine(db: AsyncSession, user_id: uuid.UUID) -> list[dict]:
    rows = (await db.execute(select(TradeDocument).where(TradeDocument.user_id == user_id)
                             .order_by(TradeDocument.created_at.desc()).limit(200))).scalars()
    return [as_dict(d) for d in rows]


def as_dict(d: TradeDocument) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"id": str(d.id), "kind": d.kind, "reference": d.reference, "status": d.status,
            "tradePaymentId": str(d.trade_payment_id) if d.trade_payment_id else None, "sha256": d.sha256,
            "dueAt": iso(d.due_at), "receivedAt": iso(d.received_at), "verifiedAt": iso(d.verified_at),
            "notes": d.notes, "hasFile": d.storage_ref is not None, "createdAt": iso(d.created_at)}


async def review(db: AsyncSession, doc_id: str, *, status: str, note: str | None, by: str) -> TradeDocument:
    try:
        doc = await db.get(TradeDocument, uuid.UUID(doc_id), with_for_update=True)
    except ValueError:
        doc = None
    if doc is None:
        raise ApiError("Document not found", status_code=404)
    if status not in ("verified", "rejected"):
        raise ApiError("Verify or reject")
    if doc.storage_ref is None:
        raise ApiError("No file has been provided yet", status_code=409)
    if status == "rejected" and not (note or "").strip():
        raise ApiError("Say why the document is rejected (the customer is told)")
    doc.status, doc.verified_by, doc.verified_at = status, by[:80], datetime.now(UTC)
    doc.notes = (note or "").strip()[:2000] or doc.notes
    await db.flush()
    return doc


async def signed_link(db: AsyncSession, doc_id: str) -> str:
    try:
        doc = await db.get(TradeDocument, uuid.UUID(doc_id))
    except ValueError:
        doc = None
    if doc is None or not doc.storage_ref:
        raise ApiError("No file for this document", status_code=404)
    if doc.storage_ref.startswith("data:"):
        from app.core.config import get_settings

        if get_settings().is_production:
            raise ApiError("Not available", status_code=404)
        return doc.storage_ref
    from app.integrations import supabase_client

    try:
        return await supabase_client.signed_url(doc.storage_ref, expires_in=120)
    except RuntimeError as e:
        raise ApiError(str(e), status_code=503) from e
