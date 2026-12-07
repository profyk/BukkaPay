"""Identity verification through Smile ID (app.integrations.smileid).

    1. App: POST /api/kyc/smile/start            name, document, number, consent → a one-time session (20 min)
                                                 and the page to open: {PAY_WEB_URL}/verify/<session>
    2. Page: GET  /api/public/kyc/smile/<s>       a Smile token bound to this customer, product and ID number
       Smile's Web SDK: consent, selfie with liveness, document photos → straight to Smile (never via us)
    3. Page: POST /api/public/kyc/smile/<s>/submitted   Smile's job id (session then closed)
    4. Smile: POST /api/webhooks/smileid          signed verdict → our decision:
              clear      → approved (after our own sanctions screening, as for every approval)
              block      → rejected, the customer may try again
              attention / error → "review": the compliance team decides in the admin KYC queue
       Images Smile returns (image_links) are copied into our private bucket as kyc_documents (source smileid),
       so the CDD record is ours, under our retention rules, not only the partner's.
    5. Worker: verdicts whose webhook never arrived are fetched from GET /v3/status (reconcile()).
Webhooks are at-least-once and unordered: a decided submission ignores repeats. Smile's webhook signature doesn't
cover the body, so a deciding verdict (clear / block) is confirmed with GET /v3/status before it counts.
"""
from __future__ import annotations

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.logging import log
from app.core.redis import get_redis
from app.integrations import smileid
from app.kyc import records
from app.models.enums import KycStatus
from app.models.kyc import KycSubmission
from app.models.user import User

SESSION_TTL = 20 * 60
JOB_ID = re.compile(r"^job_[0-9a-z]{10,40}$")
BLOCKED_MESSAGE = ("We couldn't verify your identity from the document and photos provided. Please try again "
                   "with your original document in good light, or contact support.")


def mode() -> str:
    """smileid | off. Production never runs Smile ID's sandbox (it doesn't verify real people)."""
    s = get_settings()
    if s.kyc_provider != "smileid" or not (s.smile_id_partner_id and s.smile_id_api_key):
        return "off"
    if s.is_production and s.smile_id_sandbox:
        return "off"
    return "smileid"


def _names(full_name: str) -> tuple[str, str]:
    parts = full_name.split()
    return (" ".join(parts[:-1]) or parts[0], parts[-1]) if parts else ("", "")


async def start(db: AsyncSession, user: User, *, full_name: str, document_type: str, document_number: str,
                consent: bool) -> dict:
    if mode() != "smileid":
        raise ApiError("Identity verification with Smile ID isn't available right now", status_code=409)
    if not consent:
        raise ApiError("Please agree to how BukkaPay handles your identity information to continue.")
    if user.kyc_status == KycStatus.APPROVED:
        raise ApiError("Your identity is already verified")
    full_name = full_name.strip()
    if len(full_name.split()) < 2:
        raise ApiError("Enter your full legal name (first and last name) as it appears on your document")
    from app.governance import onboarding
    from app.models.enums import KycDocumentType

    if document_type not in KycDocumentType.__members__.values():
        raise ApiError(f"Unsupported document type: {document_type}")
    document_number, _ = onboarding.check_kyc_document(user.residence_country, document_type, document_number.strip())
    plan = smileid.plan_for(user.residence_country, document_type)
    await records._supersede_open(db, user.id)
    now = datetime.now(UTC)
    sub = KycSubmission(user_id=user.id, method="smileid", product=plan.product,
                        country=(user.residence_country or "")[:2] or None, document_type=document_type,
                        document_number_enc=crypto.encrypt(document_number), full_name=full_name, status="started",
                        consent_version=records.CONSENT_VERSION, consent_at=now)
    db.add(sub)
    await db.flush()
    from app.trade_compliance import consents

    await consents.record(db, user.id, "s72_cross_border", version=f"kyc-{records.CONSENT_VERSION}")
    session = secrets.token_urlsafe(24)
    await get_redis().set(f"smile_session:{session}", str(sub.id), ex=SESSION_TTL)
    return {"sessionId": session, "url": f"{get_settings().pay_web_url.rstrip('/')}/verify/{session}",
            "expiresIn": SESSION_TTL, "product": plan.product}


async def _session(db: AsyncSession, session: str) -> KycSubmission:
    raw = await get_redis().get(f"smile_session:{session}") if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", session) else None
    if isinstance(raw, bytes):
        raw = raw.decode()
    sub = await db.get(KycSubmission, uuid.UUID(raw)) if raw else None
    if sub is None or sub.status != "started":
        raise ApiError("This verification link has expired. Start again in the BukkaPay app.", status_code=404)
    return sub


async def session_config(db: AsyncSession, session: str) -> dict:
    """What the verification page needs to start Smile's Web SDK. The token binds the customer and the ID details
    on Smile's side, so the page can't verify a different person or number."""
    sub = await _session(db, session)
    s = get_settings()
    client = smileid.Client()
    plan = smileid.plan_for(sub.country, sub.document_type or "")
    given, last = _names(sub.full_name or "")
    callback = f"{s.api_base_url.rstrip('/')}/api/webhooks/smileid"
    payload: dict = {"country": sub.country, "id_type": plan.id_type, "given_names": given, "last_name": last,
                     "callback_url": callback}
    if plan.product == "biometric_kyc":
        payload["id_number"] = records.document_number(sub)
    partner_params = {"submission_id": str(sub.id), "user_id": str(sub.user_id)}
    try:
        token = await client.token(product=plan.product, user_id=str(sub.user_id), partner_params=partner_params,
                                   payload=payload)
    except smileid.SmileIdError as e:
        log.error("smile_token_failed", submission_id=str(sub.id), error=str(e))
        raise ApiError("Identity verification is unavailable right now. Please try again shortly.",
                       status_code=503) from e
    return {
        "token": token, "product": plan.product, "environment": client.environment, "callbackUrl": callback,
        "partnerParams": partner_params, "script": smileid.WEB_SDK_SCRIPT,
        "partnerDetails": {"partner_id": client.partner_id, "name": "BukkaPay", "logo_url": s.smile_id_logo_url,
                           "policy_url": s.smile_id_policy_url, "theme_color": "#001A72"},
        "returnUrl": "bukkapay://kyc-verification?verify=done",
    }


async def submitted(db: AsyncSession, session: str, job_id: str | None) -> dict:
    sub = await _session(db, session)
    if job_id and JOB_ID.match(job_id):
        # The page reports Smile's job id; one already linked to another submission is ignored (a tampered page
        # can't attach someone else's verdict). The verdict itself is matched by our submission id.
        taken = (await db.execute(select(KycSubmission.id).where(KycSubmission.provider_job_id == job_id))).first()
        if taken is None:
            sub.provider_job_id = job_id
        else:
            log.warning("smile_job_id_reused", submission_id=str(sub.id))
    sub.status, sub.submitted_at = "pending", datetime.now(UTC)
    user = await db.get(User, sub.user_id)
    if user is not None:
        _mark_user_pending(user, sub)
    await get_redis().delete(f"smile_session:{session}")
    await db.flush()
    return {"status": "pending"}


def _mark_user_pending(user: User, sub: KycSubmission) -> None:
    """The customer's KYC summary (users.kyc_*) follows the latest submission."""
    if user.kyc_status == KycStatus.APPROVED:
        return
    user.kyc_full_name = sub.full_name
    user.kyc_document_type = sub.document_type  # type: ignore[assignment]
    user.kyc_document_number = records.document_number(sub)
    user.kyc_status = KycStatus.PENDING
    user.kyc_submitted_at = sub.submitted_at or datetime.now(UTC)
    user.kyc_reviewed_at = None
    user.kyc_rejection_reason = None


def _summary(body: dict) -> dict:
    """The verdict as we keep it: no image links or receipts (they are signed URLs), but the registry fields the
    check returned, which are part of the CDD record (redacted after retention)."""
    keep = ("status", "reason", "message", "product", "created_at", "completed_at", "job_id", "id_fields",
            "antifraud", "partner_params")
    return {k: body[k] for k in keep if k in body}


async def _copy_images(db: AsyncSession, sub: KycSubmission, links: dict | None) -> int:
    from app.integrations import supabase_client

    if not links or not supabase_client.is_storage_configured():
        return 0
    client = smileid.Client()
    n = 0
    for key, url in links.items():
        if not isinstance(url, str) or not url.startswith("https://"):
            continue
        try:
            data, mime = await client.download(url)
        except smileid.SmileIdError as e:
            log.warning("smile_image_copy_failed", submission_id=str(sub.id), image=key, error=str(e))
            continue
        if not data or len(data) > 10 * 1024 * 1024:
            continue
        ext = "png" if "png" in mime else "jpg"
        path = f"kyc/{sub.user_id}/smileid-{sub.id}-{re.sub(r'[^a-z0-9_]', '', key.lower())[:30]}.{ext}"
        await supabase_client.upload_to_storage("documents", path, data, content_type=mime)
        doc = await records.record_upload(db, user_id=sub.user_id, storage_ref=f"storage://documents/{path}",
                                          data=data, mime_type=mime, source="smileid")
        k = key.lower()
        doc.submission_id = sub.id
        doc.kind = "provider_selfie" if "selfie" in k else "provider_id_photo" if "photo" in k else "provider_document"
        n += 1
    await db.flush()
    return n


async def apply_verdict(db: AsyncSession, sub: KycSubmission, body: dict) -> str:
    """Record Smile's verdict and decide. Idempotent: a decided submission ignores repeats."""
    status = str(body.get("status") or "").lower()
    if status in ("", "processing"):
        return "processing"
    if sub.status in ("approved", "rejected", "superseded", "expired") or sub.provider_status in (
            "clear", "block"):
        return "ignored"
    from app.services import admin_user_service

    sub.provider_status, sub.provider_reason = status[:20], (str(body.get("reason") or "") or None)
    sub.provider_result = _summary(body)
    if not sub.provider_job_id and JOB_ID.match(str(body.get("job_id") or "")):
        sub.provider_job_id = str(body["job_id"])
    sub.submitted_at = sub.submitted_at or datetime.now(UTC)
    user = await db.get(User, sub.user_id)
    if user is None:
        return "ignored"
    if sub.status == "started":
        sub.status = "pending"
    _mark_user_pending(user, sub)
    try:
        await _copy_images(db, sub, body.get("image_links") if isinstance(body.get("image_links"), dict) else None)
    except Exception as e:  # noqa: BLE001 - the verdict still counts; copies can be fetched again by an admin
        log.error("smile_image_copy_error", submission_id=str(sub.id), error=str(e)[:200])
    now = datetime.now(UTC)
    if status == "clear":
        await admin_user_service.approve_kyc(db, user)
        if user.kyc_status == KycStatus.APPROVED:
            sub.status, sub.decided_by = "approved", "smileid"
        else:  # our sanctions screening held it: compliance decides
            sub.status, sub.decided_by = "review", "system"
            sub.decision_reason = "Held by sanctions screening after Smile ID cleared the identity"
    elif status == "block":
        await admin_user_service.reject_kyc(db, user, BLOCKED_MESSAGE)
        sub.status, sub.decided_by, sub.decision_reason = "rejected", "smileid", sub.provider_reason
    else:  # attention / error: a person decides
        sub.status = "review"
        sub.decision_reason = f"Smile ID: {status}" + (f" ({sub.provider_reason})" if sub.provider_reason else "")
    sub.decided_at = now if sub.status in ("approved", "rejected") else None
    await db.flush()
    return sub.status


async def handle_webhook(db: AsyncSession, body: dict) -> str:
    raw_params = body.get("partner_params")
    params: dict = raw_params if isinstance(raw_params, dict) else {}
    sub = None
    sid = str(params.get("submission_id") or "")
    try:
        sub = await db.get(KycSubmission, uuid.UUID(sid), with_for_update=True) if sid else None
    except ValueError:
        sub = None
    if sub is None and body.get("job_id"):
        sub = (await db.execute(select(KycSubmission).where(KycSubmission.provider_job_id == str(body["job_id"]))
                                .with_for_update())).scalar_one_or_none()
    if sub is None or sub.method != "smileid":
        return "unknown"
    # Smile's webhook signature covers the timestamp and partner id, not the body. So a verdict that decides
    # anything (clear / block) is confirmed server-to-server before it counts.
    status = str(body.get("status") or "").lower()
    if status in ("clear", "block"):
        job = sub.provider_job_id or (str(body.get("job_id")) if JOB_ID.match(str(body.get("job_id") or "")) else None)
        if not job:
            body = {**body, "status": "attention", "reason": "unconfirmed_verdict"}
        else:
            try:
                confirmed = str((await smileid.Client().status(job)).get("status") or "").lower()
            except smileid.SmileIdError as e:
                log.warning("smile_confirm_failed", submission_id=str(sub.id), error=str(e))
                return "processing"  # the worker's reconcile() asks again
            if confirmed != status:
                log.warning("smile_verdict_mismatch", submission_id=str(sub.id), webhook=status, api=confirmed)
                body = {**body, "status": confirmed or "processing"}
    return await apply_verdict(db, sub, body)


async def reconcile(db: AsyncSession) -> int:
    """Worker: Smile jobs submitted over 20 minutes ago with no verdict yet — ask Smile."""
    if mode() != "smileid":
        return 0
    cutoff = datetime.now(UTC) - timedelta(minutes=20)
    subs = (await db.execute(select(KycSubmission).where(
        KycSubmission.method == "smileid", KycSubmission.status == "pending",
        KycSubmission.provider_status.is_(None), KycSubmission.provider_job_id.is_not(None),
        KycSubmission.submitted_at <= cutoff).limit(50))).scalars().all()
    client = smileid.Client()
    n = 0
    for sub in subs:
        try:
            result = await client.status(str(sub.provider_job_id))
        except smileid.SmileIdError as e:
            log.warning("smile_reconcile_failed", submission_id=str(sub.id), error=str(e))
            continue
        if await apply_verdict(db, sub, result) not in ("processing", "ignored"):
            n += 1
        await db.commit()
    return n
