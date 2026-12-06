"""POPIA accountability registers: data subject requests (s23–s25), security compromises (s22) and cross-border
partners (s72). Tables in app.models.regulatory; exported by app.compliance.exports.popia_register."""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.regulatory import CrossBorderPartner, DsarRequest, PrivacyIncident

DSAR_DAYS = 30
GROUNDS = ("adequate_law", "binding_agreement", "consent", "contract_with_subject", "contract_in_interest",
           "benefit_of_subject", "to_be_confirmed")


def _ref(prefix: str) -> str:
    return f"BKP-{prefix}-{datetime.now(UTC):%Y%m%d}-{secrets.token_hex(3).upper()}"


def _dt(v) -> datetime | None:
    if v in (None, ""):
        return None
    d = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


async def _get(db: AsyncSession, model, item_id: str):
    try:
        row = await db.get(model, uuid.UUID(item_id), with_for_update=True)
    except ValueError:
        row = None
    if row is None:
        raise ApiError("Not found", status_code=404)
    return row


# ─── data subject requests ─────────────────────────────────────────────────


async def create_dsar(db: AsyncSession, body: dict, *, by: str) -> DsarRequest:
    received = _dt(body.get("receivedAt")) or datetime.now(UTC)
    kind = body.get("kind") or "access"
    if kind not in ("access", "correction", "deletion", "objection", "other"):
        raise ApiError("Unknown request type")
    if not (body.get("requesterName") or "").strip() or not (body.get("requesterContact") or "").strip():
        raise ApiError("Record who made the request and how to reach them")
    user_id = None
    if body.get("userId"):
        try:
            user_id = uuid.UUID(str(body["userId"]))
        except ValueError as e:
            raise ApiError("Unknown customer id") from e
    d = DsarRequest(reference=_ref("DSAR"), user_id=user_id, requester_name=body["requesterName"].strip()[:200],
                    requester_contact=body["requesterContact"].strip()[:200], kind=kind,
                    channel=(body.get("channel") or "email")[:20], received_at=received,
                    due_at=received + timedelta(days=DSAR_DAYS), status="received", handled_by=by[:80])
    db.add(d)
    await db.flush()
    return d


async def update_dsar(db: AsyncSession, item_id: str, body: dict, *, by: str) -> DsarRequest:
    d = await _get(db, DsarRequest, item_id)
    if d.status in ("completed", "refused", "withdrawn") and body.get("status") not in (None, d.status):
        raise ApiError("This request is closed", status_code=409)
    if "identityVerifiedAt" in body:
        d.identity_verified_at = _dt(body["identityVerifiedAt"]) or datetime.now(UTC)
    for key, attr in (("outcome", "outcome"), ("refusalGround", "refusal_ground")):
        if key in body:
            setattr(d, attr, (body[key] or "").strip()[:4000] or None)
    status = body.get("status")
    if status:
        if status not in ("received", "verifying", "in_progress", "completed", "refused", "withdrawn"):
            raise ApiError("Unknown status")
        if status == "refused" and not (d.refusal_ground or "").strip():
            raise ApiError("Give the legal ground for refusing (e.g. FICA requires these records to be kept)")
        if status in ("completed", "refused") and not (d.outcome or "").strip():
            raise ApiError("Record what was provided or done (the outcome)")
        if status in ("completed", "refused") and d.identity_verified_at is None:
            raise ApiError("Verify the requester's identity before answering (POPIA s23)")
        d.status = status
        if status in ("completed", "refused") and d.responded_at is None:
            d.responded_at = datetime.now(UTC)
    d.handled_by = by[:80]
    await db.flush()
    return d


# ─── security compromises ──────────────────────────────────────────────────


async def create_incident(db: AsyncSession, body: dict, *, by: str) -> PrivacyIncident:
    if not (body.get("title") or "").strip() or not (body.get("description") or "").strip():
        raise ApiError("Describe the incident")
    sev = body.get("severity") or "medium"
    if sev not in ("low", "medium", "high", "critical"):
        raise ApiError("Unknown severity")
    i = PrivacyIncident(reference=_ref("INC"), title=body["title"].strip()[:300], description=body["description"].strip(),
                        detected_at=_dt(body.get("detectedAt")) or datetime.now(UTC),
                        occurred_at=_dt(body.get("occurredAt")), severity=sev,
                        data_categories=[str(c)[:60] for c in body.get("dataCategories") or []][:30],
                        affected_count=body.get("affectedCount"), status="open", reported_by=by[:80])
    db.add(i)
    await db.flush()
    return i


async def update_incident(db: AsyncSession, item_id: str, body: dict, *, by: str) -> PrivacyIncident:
    i = await _get(db, PrivacyIncident, item_id)
    if i.status == "closed":
        raise ApiError("This incident is closed", status_code=409)
    for key, attr in (("containedAt", "contained_at"), ("regulatorNotifiedAt", "regulator_notified_at"),
                      ("subjectsNotifiedAt", "subjects_notified_at")):
        if key in body:
            setattr(i, attr, _dt(body[key]))
    for key, attr in (("regulatorReference", "regulator_reference"), ("notNotifiedReason", "not_notified_reason"),
                      ("rootCause", "root_cause"), ("remediation", "remediation")):
        if key in body:
            setattr(i, attr, (body[key] or "").strip()[:4000] or None)
    if "affectedCount" in body:
        i.affected_count = body["affectedCount"]
    if "dataCategories" in body:
        i.data_categories = [str(c)[:60] for c in body["dataCategories"] or []][:30]
    status = body.get("status")
    if status:
        if status not in ("open", "contained", "notified", "closed"):
            raise ApiError("Unknown status")
        if status == "closed":
            notified = i.regulator_notified_at and i.subjects_notified_at
            if not notified and not (i.not_notified_reason or "").strip():
                raise ApiError("Before closing: record when the Information Regulator and the people affected were "
                               "notified (POPIA s22), or why notification wasn't required")
            if not (i.root_cause or "").strip() or not (i.remediation or "").strip():
                raise ApiError("Before closing: record the root cause and the remediation")
            i.closed_at = datetime.now(UTC)
        i.status = status
    await db.flush()
    return i


# ─── cross-border partners ─────────────────────────────────────────────────


async def upsert_partner(db: AsyncSession, body: dict, item_id: str | None = None) -> CrossBorderPartner:
    p = await _get(db, CrossBorderPartner, item_id) if item_id else CrossBorderPartner(status="pending_review")
    if not item_id:
        if not (body.get("name") or "").strip():
            raise ApiError("Name the partner")
        db.add(p)
    if "name" in body:
        p.name = body["name"].strip()[:200]
    if "role" in body:
        if body["role"] not in ("operator", "third_party", "joint"):
            raise ApiError("Unknown role")
        p.role = body["role"]
    for key, attr in (("countries", "countries"), ("dataCategories", "data_categories")):
        if key in body:
            setattr(p, attr, [str(c).strip()[:60] for c in body[key] or [] if str(c).strip()][:40])
    if "countries" in body:
        p.countries = [c.upper()[:2] for c in p.countries]
    if "purpose" in body:
        p.purpose = (body["purpose"] or "").strip()[:2000]
    if "s72Ground" in body:
        if body["s72Ground"] not in GROUNDS:
            raise ApiError("Unknown POPIA s72 ground")
        p.s72_ground = body["s72Ground"]
    for key, attr in (("agreementReference", "agreement_reference"), ("notes", "notes")):
        if key in body:
            setattr(p, attr, (body[key] or "").strip()[:2000] or None)
    for key, attr in (("agreementSignedOn", "agreement_signed_on"), ("lastReviewedOn", "last_reviewed_on")):
        if key in body:
            setattr(p, attr, _d(body[key]))
    if body.get("status"):
        if body["status"] not in ("pending_review", "active", "ended"):
            raise ApiError("Unknown status")
        if body["status"] == "active" and (p.s72_ground == "to_be_confirmed" or not p.countries
                                           or not p.agreement_reference):
            raise ApiError("Before marking active: record the countries, the s72 ground and the agreement")
        p.status = body["status"]
    if not p.role:
        p.role = "operator"
    if not p.s72_ground:
        p.s72_ground = "to_be_confirmed"
    if not p.purpose:
        raise ApiError("Describe what the partner does with the data")
    await db.flush()
    return p


def dsar_dict(d: DsarRequest) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"id": str(d.id), "reference": d.reference, "userId": str(d.user_id) if d.user_id else None,
            "requesterName": d.requester_name, "requesterContact": d.requester_contact, "kind": d.kind,
            "channel": d.channel, "receivedAt": iso(d.received_at), "identityVerifiedAt": iso(d.identity_verified_at),
            "dueAt": iso(d.due_at), "status": d.status, "outcome": d.outcome, "refusalGround": d.refusal_ground,
            "respondedAt": iso(d.responded_at), "handledBy": d.handled_by,
            "overdue": d.status not in ("completed", "refused", "withdrawn") and d.due_at < datetime.now(UTC)}


def incident_dict(i: PrivacyIncident) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"id": str(i.id), "reference": i.reference, "title": i.title, "description": i.description,
            "severity": i.severity, "status": i.status, "detectedAt": iso(i.detected_at),
            "occurredAt": iso(i.occurred_at), "containedAt": iso(i.contained_at), "dataCategories": i.data_categories,
            "affectedCount": i.affected_count, "regulatorNotifiedAt": iso(i.regulator_notified_at),
            "regulatorReference": i.regulator_reference, "subjectsNotifiedAt": iso(i.subjects_notified_at),
            "notNotifiedReason": i.not_notified_reason, "rootCause": i.root_cause, "remediation": i.remediation,
            "closedAt": iso(i.closed_at)}


def partner_dict(p: CrossBorderPartner) -> dict:
    return {"id": str(p.id), "name": p.name, "role": p.role, "countries": p.countries,
            "dataCategories": p.data_categories, "purpose": p.purpose, "s72Ground": p.s72_ground,
            "agreementReference": p.agreement_reference,
            "agreementSignedOn": p.agreement_signed_on.isoformat() if p.agreement_signed_on else None,
            "lastReviewedOn": p.last_reviewed_on.isoformat() if p.last_reviewed_on else None, "status": p.status,
            "notes": p.notes}


async def lists(db: AsyncSession) -> dict:
    return {
        "dsars": [dsar_dict(d) for d in (await db.execute(select(DsarRequest)
                                                          .order_by(DsarRequest.received_at.desc()).limit(300))).scalars()],
        "incidents": [incident_dict(i) for i in (await db.execute(
            select(PrivacyIncident).order_by(PrivacyIncident.detected_at.desc()).limit(300))).scalars()],
        "partners": [partner_dict(p) for p in (await db.execute(
            select(CrossBorderPartner).order_by(CrossBorderPartner.name))).scalars()],
    }
