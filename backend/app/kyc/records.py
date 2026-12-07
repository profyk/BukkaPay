"""Identity-verification records: the FICA / POPIA rules in one place (tables: app.models.kyc).

Lifecycle
    upload (purpose "kyc")   → kyc_documents row (owner, SHA-256, type, size), not yet part of a submission
    submit                   → kyc_submissions row with the customer's consent; the uploads are attached to it
                               (only the customer's own, unused, undestroyed uploads), earlier open attempts
                               are marked superseded (kept, never deleted)
    decision                 → approved / rejected / review, with who decided (admin id, "smileid", "system")
    account closed           → retain_until = closure + KYC_RETENTION_YEARS (FICA: at least 5 years)
    after retain_until       → images destroyed in storage, personal fields redacted (POPIA s14), unless a
                               legal hold is on; the de-identified row stays as proof the record existed
    never-submitted uploads  → destroyed after KYC_ORPHAN_UPLOAD_DAYS
Staff access to any image is logged (kyc_access_log) and served only as a 2-minute signed link.
"""
from __future__ import annotations

import base64
import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.models.kyc import KycAccessLog, KycDocument, KycSubmission

# Bump when the consent wording in the apps changes; each submission records the version the customer saw.
CONSENT_VERSION = "2026-12-06"
CONSENT_TEXT = (
    "I agree that BukkaPay may collect and process my identity document, ID number and photos of my face "
    "(biometric information) to verify my identity, as the Financial Intelligence Centre Act requires. "
    "BukkaPay keeps these records for as long as I am a customer and for at least five years afterwards, then "
    "destroys them. They may be checked by BukkaPay's verification partner Smile ID, including outside South "
    "Africa, under a data-processing agreement. I can ask to see the information held about me."
)
SIGNED_LINK_SECONDS = 120
OPEN = ("started", "pending", "review")


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def decode_inline(ref: str) -> bytes:
    """Bytes of a data: URI (development without file storage)."""
    return base64.b64decode(ref.split(",", 1)[1]) if ref.startswith("data:") and "," in ref else b""


# ─── uploads and submissions ───────────────────────────────────────────────


async def record_upload(db: AsyncSession, *, user_id: uuid.UUID, storage_ref: str, data: bytes, mime_type: str,
                        source: str = "customer") -> KycDocument:
    doc = KycDocument(user_id=user_id, storage_ref=storage_ref, sha256=sha256_of(data), mime_type=mime_type[:40],
                      size_bytes=len(data), source=source)
    db.add(doc)
    await db.flush()
    return doc


async def _own_upload(db: AsyncSession, user_id: uuid.UUID, ref: str | None, what: str,
                      exclude: set[uuid.UUID]) -> KycDocument:
    ref = (ref or "").strip()
    if not ref:
        raise ApiError(f"Add a photo of {what}. If you don't see this step, please update the app.")
    doc = (await db.execute(select(KycDocument).where(
        KycDocument.storage_ref == ref, KycDocument.user_id == user_id, KycDocument.submission_id.is_(None),
        KycDocument.purged_at.is_(None), KycDocument.source == "customer",
        KycDocument.id.not_in(exclude or {uuid.UUID(int=0)}))
        .order_by(KycDocument.created_at.desc()).limit(1).with_for_update())).scalar_one_or_none()
    if doc is None:  # not this customer's own, unused upload
        raise ApiError(f"The photo of {what} couldn't be used. Please take it again.")
    return doc


async def _supersede_open(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(update(KycSubmission).where(KycSubmission.user_id == user_id, KycSubmission.status.in_(OPEN))
                     .values(status="superseded"))


async def create_manual(db: AsyncSession, *, user_id: uuid.UUID, country: str | None, document_type: str,
                        document_number: str, full_name: str, consent: bool,
                        photos: dict[str, tuple[str | None, str]]) -> KycSubmission:
    """`photos`: kind → (storage ref, what it shows). Every listed photo is required."""
    if not consent:
        raise ApiError("Please agree to how BukkaPay handles your identity information to continue.")
    docs: dict[str, KycDocument] = {}
    for kind, (ref, what) in photos.items():  # each photo is a different upload
        docs[kind] = await _own_upload(db, user_id, ref, what, {d.id for d in docs.values()})
    await _supersede_open(db, user_id)
    now = datetime.now(UTC)
    sub = KycSubmission(user_id=user_id, method="manual", country=(country or "")[:2] or None,
                        document_type=document_type, document_number_enc=crypto.encrypt(document_number),
                        full_name=full_name, status="pending", consent_version=CONSENT_VERSION, consent_at=now,
                        submitted_at=now)
    db.add(sub)
    await db.flush()
    from app.trade_compliance import consents

    await consents.record(db, user_id, "s72_cross_border", version=f"kyc-{CONSENT_VERSION}")
    for kind, doc in docs.items():
        doc.submission_id, doc.kind = sub.id, kind
    await db.flush()
    return sub


async def latest(db: AsyncSession, user_id: uuid.UUID) -> KycSubmission | None:
    return (await db.execute(select(KycSubmission).where(KycSubmission.user_id == user_id,
                                                         KycSubmission.status != "superseded")
                             .order_by(KycSubmission.created_at.desc()).limit(1))).scalar_one_or_none()


async def record_decision(db: AsyncSession, user_id: uuid.UUID, *, status: str, by: str,
                          reason: str | None = None) -> None:
    sub = await latest(db, user_id)
    if sub is None or sub.status in ("approved", "rejected", "expired"):
        return
    sub.status, sub.decided_at, sub.decided_by, sub.decision_reason = status, datetime.now(UTC), by[:80], reason
    await db.flush()


async def documents_of(db: AsyncSession, submission_id: uuid.UUID) -> list[KycDocument]:
    return list((await db.execute(select(KycDocument).where(KycDocument.submission_id == submission_id)
                                  .order_by(KycDocument.created_at))).scalars().all())


def document_number(sub: KycSubmission) -> str | None:
    return crypto.decrypt(sub.document_number_enc) if sub.document_number_enc else None


# ─── retention (FICA) and destruction (POPIA) ──────────────────────────────


async def start_retention(db: AsyncSession, user_id: uuid.UUID, relationship_ended_at: datetime) -> None:
    """The customer relationship ended (account closed): keep every record for the retention period from now."""
    until = relationship_ended_at + timedelta(days=round(365.25 * get_settings().kyc_retention_years))
    await db.execute(update(KycSubmission).where(KycSubmission.user_id == user_id,
                                                 KycSubmission.retain_until.is_(None),
                                                 KycSubmission.purged_at.is_(None))
                     .values(retain_until=until))
    await db.execute(update(KycSubmission).where(KycSubmission.user_id == user_id, KycSubmission.status.in_(OPEN))
                     .values(status="expired"))


async def set_legal_hold(db: AsyncSession, submission_id: str, *, hold: bool, reason: str, admin_id: str,
                         ip: str | None) -> KycSubmission:
    if not reason.strip():
        raise ApiError("Give the reason (e.g. the FIC request or case number)")
    sub = await db.get(KycSubmission, uuid.UUID(submission_id))
    if sub is None:
        raise ApiError("Record not found", status_code=404)
    if sub.purged_at is not None:
        raise ApiError("This record was already destroyed after its retention period", status_code=409)
    sub.legal_hold, sub.legal_hold_reason = hold, reason.strip()[:500]
    db.add(KycAccessLog(admin_id=admin_id, user_id=sub.user_id, submission_id=sub.id,
                        action="legal_hold_on" if hold else "legal_hold_off", reason=reason.strip()[:500], ip=ip))
    await db.flush()
    return sub


async def _destroy_file(ref: str | None) -> None:
    if not ref or not ref.startswith("storage://"):
        return
    from app.integrations import supabase_client

    await supabase_client.delete_from_storage(ref)


async def purge_expired(db: AsyncSession, *, now: datetime | None = None) -> dict:
    """Daily (worker): destroy what is past its retention period. Each item commits on its own, so one storage
    failure doesn't block the rest (it is retried the next day)."""
    now = now or datetime.now(UTC)
    s = get_settings()
    done = {"submissions": 0, "documents": 0, "orphans": 0, "errors": 0}
    due = (await db.execute(select(KycSubmission.id).where(
        KycSubmission.purged_at.is_(None), KycSubmission.legal_hold.is_(False),
        KycSubmission.retain_until.is_not(None), KycSubmission.retain_until <= now).limit(500))).scalars().all()
    for sid in due:
        try:
            for doc in await documents_of(db, sid):
                if doc.purged_at is None:
                    await _destroy_file(doc.storage_ref)
                    doc.storage_ref, doc.purged_at = None, now
                    done["documents"] += 1
            sub = await db.get(KycSubmission, sid)
            assert sub is not None
            sub.document_number_enc = sub.full_name = sub.provider_result = sub.provider_reason = None
            sub.decision_reason = None
            sub.purged_at = now
            await db.commit()
            done["submissions"] += 1
        except Exception as e:  # noqa: BLE001 - keep going; retried tomorrow
            await db.rollback()
            done["errors"] += 1
            log.error("kyc_purge_failed", submission_id=str(sid), error=str(e)[:200])
    cutoff = now - timedelta(days=max(1, s.kyc_orphan_upload_days))
    orphans = (await db.execute(select(KycDocument).where(
        KycDocument.submission_id.is_(None), KycDocument.purged_at.is_(None),
        KycDocument.created_at <= cutoff).limit(1000))).scalars().all()
    for doc in orphans:
        try:
            await _destroy_file(doc.storage_ref)
            doc.storage_ref, doc.purged_at = None, now
            await db.commit()
            done["orphans"] += 1
        except Exception as e:  # noqa: BLE001
            await db.rollback()
            done["errors"] += 1
            log.error("kyc_orphan_purge_failed", document_id=str(doc.id), error=str(e)[:200])
    return done


# ─── staff access (POPIA s19) and the customer's own view (s23) ────────────


async def open_document(db: AsyncSession, document_id: str, *, admin_id: str, ip: str | None,
                        reason: str | None) -> str:
    try:
        doc = await db.get(KycDocument, uuid.UUID(document_id))
    except ValueError:
        doc = None
    if doc is None:
        raise ApiError("Document not found", status_code=404)
    if doc.purged_at is not None or not doc.storage_ref:
        raise ApiError("This image was destroyed after its retention period", status_code=410)
    db.add(KycAccessLog(admin_id=admin_id, user_id=doc.user_id, submission_id=doc.submission_id,
                        document_id=doc.id, action="view_document", reason=(reason or "")[:500] or None, ip=ip))
    await db.flush()
    if doc.storage_ref.startswith("data:"):
        if get_settings().is_production:
            raise ApiError("Not available", status_code=404)
        return doc.storage_ref
    from app.integrations import supabase_client

    try:
        return await supabase_client.signed_url(doc.storage_ref, expires_in=SIGNED_LINK_SECONDS)
    except RuntimeError as e:
        raise ApiError(str(e), status_code=503) from e


async def access_log(db: AsyncSession, user_id: uuid.UUID, limit: int = 100) -> list[dict]:
    rows = (await db.execute(select(KycAccessLog).where(KycAccessLog.user_id == user_id)
                             .order_by(KycAccessLog.created_at.desc()).limit(limit))).scalars().all()
    return [{"adminId": r.admin_id, "action": r.action, "documentId": str(r.document_id) if r.document_id else None,
             "reason": r.reason, "at": r.created_at.isoformat()} for r in rows]


async def customer_records(db: AsyncSession, user_id: uuid.UUID) -> dict:
    """What BukkaPay holds about the customer's identity verification (POPIA s23): metadata, not the images."""
    subs = (await db.execute(select(KycSubmission).where(KycSubmission.user_id == user_id)
                             .order_by(KycSubmission.created_at.desc()))).scalars().all()
    out = []
    for sub in subs:
        docs = await documents_of(db, sub.id)
        number = document_number(sub)
        out.append({
            "id": str(sub.id), "method": sub.method, "status": sub.status, "documentType": sub.document_type,
            "documentNumber": f"••••{number[-4:]}" if number else None, "country": sub.country,
            "submittedAt": sub.submitted_at.isoformat() if sub.submitted_at else None,
            "decidedAt": sub.decided_at.isoformat() if sub.decided_at else None,
            "consentVersion": sub.consent_version, "consentAt": sub.consent_at.isoformat(),
            "retainUntil": sub.retain_until.isoformat() if sub.retain_until else None,
            "destroyed": sub.purged_at is not None,
            "photos": [{"kind": d.kind, "source": d.source, "destroyed": d.purged_at is not None} for d in docs],
        })
    return {"records": out, "retentionYears": get_settings().kyc_retention_years,
            "consent": {"version": CONSENT_VERSION, "text": CONSENT_TEXT}}
