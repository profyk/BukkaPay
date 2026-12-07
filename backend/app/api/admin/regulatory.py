"""Regulatory reporting for the compliance team (app.compliance). Every route needs compliance permissions:
reading compliance.view; deciding, filing, exporting and editing registers compliance.manage. The FIC register is
never exposed outside these routes (tipping-off, FICA s29(3)).

    /api/admin/compliance/aml-alerts …          the CTR / STR / SAR register, decisions, goAML files, filing
    /api/admin/compliance/goaml-settings        reporting-entity particulars, FIC code lists, FIC XSD
    /api/admin/compliance/exports …             Download 3 (FICA pack), Download 4 (POPIA register), sign-off
    /api/admin/compliance/popia …               DSARs, security compromises, cross-border partners
"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.compliance import alerts, exports, goaml, popia
from app.core.errors import ApiError
from app.db.deps import get_db
from app.schemas.base import CamelModel

router = APIRouter(prefix="/compliance", tags=["admin-regulatory"])


def _who(ctx: AdminContext) -> tuple[str, str]:
    if ctx.admin is None:
        return "master-key", "Master key"
    return str(ctx.admin.id), ctx.admin.name or ctx.admin.email


# ─── FIC register (aml_alerts) and goAML ───────────────────────────────────


@router.get("/aml-alerts")
async def list_alerts(status: str | None = Query(default="active"), report_type: str | None = Query(default=None),
                      q: str | None = Query(default=None), _=Depends(require("compliance.view")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return {"alerts": await alerts.listing(db, status=status or None, report_type=report_type, q=q),
            "counts": await alerts.counts(db), "indicators": await goaml.indicator_options(db)}


@router.get("/aml-alerts/{alert_id}")
async def get_alert(alert_id: str, _=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    return alerts.as_dict(await alerts.get(db, alert_id))


class AlertIn(CamelModel):
    user_id: str | None = None
    report_type: str | None = None
    references: list[str] = []
    reason: str | None = None


@router.post("/aml-alerts", status_code=201)
async def create_alert(body: AlertIn, ctx: AdminContext = Depends(require("compliance.manage")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    import uuid

    try:
        uid = uuid.UUID(body.user_id) if body.user_id else None
    except ValueError as e:
        raise ApiError("Unknown customer id") from e
    txs = await alerts.resolve_references(db, body.references)
    a = await alerts.create(db, source="manual", report_type=body.report_type, user_id=uid, transactions=txs,
                            reason=body.reason)
    a.decided_by = _who(ctx)[0]
    return alerts.as_dict(a)


class AlertUpdate(CamelModel):
    report_type: str | None = None
    reason: str | None = None
    action: str | None = None
    indicators: list[str] | None = None
    references: list[str] | None = None
    assigned_to: str | None = None


@router.patch("/aml-alerts/{alert_id}")
async def update_alert(alert_id: str, body: AlertUpdate, ctx: AdminContext = Depends(require("compliance.manage")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    a = await alerts.get(db, alert_id)
    return alerts.as_dict(await alerts.update(db, a, by=_who(ctx)[0], **body.model_dump()))


class DismissIn(CamelModel):
    reason: str


@router.post("/aml-alerts/{alert_id}/dismiss")
async def dismiss_alert(alert_id: str, body: DismissIn, ctx: AdminContext = Depends(require("compliance.manage")),
                        db: AsyncSession = Depends(get_db)) -> dict:
    return alerts.as_dict(await alerts.dismiss(db, await alerts.get(db, alert_id), by=_who(ctx)[0], reason=body.reason))


@router.post("/aml-alerts/{alert_id}/goaml")
async def goaml_file(alert_id: str, ctx: AdminContext = Depends(require("compliance.manage")),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """Build and validate the goAML XML. The file comes back with its SHA-256 and every problem found."""
    out = await goaml.generate(db, await alerts.get(db, alert_id), by=_who(ctx)[0])
    return {**out, "xml": out["xml"].decode("utf-8")}


class FiledIn(CamelModel):
    fic_reference: str
    via: str = "xml"


@router.post("/aml-alerts/{alert_id}/filed")
async def alert_filed(alert_id: str, body: FiledIn, ctx: AdminContext = Depends(require("compliance.manage")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    if body.via not in ("xml", "web_form"):
        raise ApiError("via must be xml or web_form")
    a = await alerts.mark_filed(db, await alerts.get(db, alert_id), by=_who(ctx)[0], fic_reference=body.fic_reference,
                                via=body.via)
    return alerts.as_dict(a)


@router.get("/goaml-settings")
async def get_goaml_settings(_=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    return await goaml.config_status(db)


class GoamlSettingsIn(CamelModel):
    values: dict | None = None
    xsd: str | None = None
    xsd_name: str | None = None


@router.put("/goaml-settings")
async def put_goaml_settings(body: GoamlSettingsIn, ctx: AdminContext = Depends(require("compliance.manage")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    if body.xsd is not None and len(body.xsd) > 5_000_000:
        raise ApiError("The XSD is too large")
    await goaml.save_settings(db, values=body.values, xsd=body.xsd, xsd_name=body.xsd_name, by=_who(ctx)[0])
    return await goaml.config_status(db)


# ─── Downloads 3 and 4 ─────────────────────────────────────────────────────


class PeriodIn(CamelModel):
    period_start: date
    period_end: date


def _zip_response(data: bytes, name: str, export) -> Response:
    return Response(content=data, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Export-Id": str(export.id),
        "X-Manifest-Sha256": export.manifest_sha256, "Cache-Control": "no-store",
        "Access-Control-Expose-Headers": "X-Export-Id, X-Manifest-Sha256, Content-Disposition"})


@router.post("/exports/fica-pack")
async def fica_pack(body: PeriodIn, ctx: AdminContext = Depends(require("compliance.manage")),
                    db: AsyncSession = Depends(get_db)) -> Response:
    by, name = _who(ctx)
    data, export = await exports.fica_pack(db, body.period_start, body.period_end, by=by, by_name=name)
    return _zip_response(data, f"bukkapay-fica-pack-{body.period_start}-{body.period_end}.zip", export)


@router.post("/exports/popia-register")
async def popia_register(body: PeriodIn, ctx: AdminContext = Depends(require("compliance.manage")),
                         db: AsyncSession = Depends(get_db)) -> Response:
    by, name = _who(ctx)
    data, export = await exports.popia_register(db, body.period_start, body.period_end, by=by, by_name=name)
    return _zip_response(data, f"bukkapay-popia-register-{body.period_start}-{body.period_end}.zip", export)


@router.get("/exports")
async def export_history(kind: str | None = Query(default=None), _=Depends(require("compliance.view")),
                         db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await exports.history(db, kind)


@router.get("/exports/{export_id}/summary.pdf")
async def export_summary(export_id: str, _=Depends(require("compliance.view")),
                         db: AsyncSession = Depends(get_db)) -> Response:
    import uuid

    from app.models.regulatory import ComplianceExport

    try:
        export = await db.get(ComplianceExport, uuid.UUID(export_id))
    except ValueError:
        export = None
    if export is None or export.kind == "goaml_xml":
        raise ApiError("Export not found", status_code=404)
    return Response(content=exports.attestation_pdf(export), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{export.kind}-{export.id}.pdf"',
                             "Cache-Control": "no-store"})


class SignOffIn(CamelModel):
    name: str
    manifest_sha256: str


@router.post("/exports/{export_id}/sign-off")
async def export_sign_off(export_id: str, body: SignOffIn, ctx: AdminContext = Depends(require("compliance.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    e = await exports.sign_off(db, export_id, by=_who(ctx)[0], name=body.name, manifest_sha256=body.manifest_sha256)
    return {"id": str(e.id), "signedOffBy": e.signed_off_name,
            "signedOffAt": e.signed_off_at.isoformat() if e.signed_off_at else None}


# ─── POPIA registers ───────────────────────────────────────────────────────


@router.get("/popia")
async def popia_lists(_=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    return await popia.lists(db)


@router.post("/popia/dsars", status_code=201)
async def create_dsar(body: dict, ctx: AdminContext = Depends(require("compliance.manage")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return popia.dsar_dict(await popia.create_dsar(db, body, by=_who(ctx)[0]))


@router.patch("/popia/dsars/{item_id}")
async def update_dsar(item_id: str, body: dict, ctx: AdminContext = Depends(require("compliance.manage")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    return popia.dsar_dict(await popia.update_dsar(db, item_id, body, by=_who(ctx)[0]))


@router.post("/popia/incidents", status_code=201)
async def create_incident(body: dict, ctx: AdminContext = Depends(require("compliance.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    return popia.incident_dict(await popia.create_incident(db, body, by=_who(ctx)[0]))


@router.patch("/popia/incidents/{item_id}")
async def update_incident(item_id: str, body: dict, ctx: AdminContext = Depends(require("compliance.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    return popia.incident_dict(await popia.update_incident(db, item_id, body, by=_who(ctx)[0]))


@router.post("/popia/partners", status_code=201)
async def create_partner(body: dict, _=Depends(require("compliance.manage")), db: AsyncSession = Depends(get_db)) -> dict:
    return popia.partner_dict(await popia.upsert_partner(db, body))


@router.patch("/popia/partners/{item_id}")
async def update_partner(item_id: str, body: dict, _=Depends(require("compliance.manage")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    return popia.partner_dict(await popia.upsert_partner(db, body, item_id))


# ─── Trade compliance: subjects, corporate limits, EDD queue, documents, BoP codes, Downloads 1–3 ─────


@router.get("/subjects")
async def list_subjects(tier: int | None = Query(default=None), risk: str | None = Query(default=None),
                        subject_type: str | None = Query(default=None), _=Depends(require("compliance.view")),
                        db: AsyncSession = Depends(get_db)) -> list[dict]:
    from sqlalchemy import select

    from app.models.merchant import Merchant
    from app.models.trade_compliance import KycKybRecord
    from app.models.user import User

    q = select(KycKybRecord, User.name, User.email, Merchant.business_name) \
        .outerjoin(User, User.id == KycKybRecord.user_id).outerjoin(Merchant, Merchant.id == KycKybRecord.merchant_id)
    if tier is not None:
        q = q.where(KycKybRecord.tier == tier)
    if risk:
        q = q.where(KycKybRecord.risk_rating == risk)
    if subject_type:
        q = q.where(KycKybRecord.subject_type == subject_type)
    rows = (await db.execute(q.order_by(KycKybRecord.updated_at.desc().nulls_last()).limit(300))).all()
    return [{"id": str(r.id), "subjectType": r.subject_type, "name": biz or name, "email": email, "tier": r.tier,
             "riskRating": r.risk_rating, "screeningStatus": r.screening_status,
             "preApprovedTradeLimitZar": str(r.pre_approved_trade_limit_zar) if r.pre_approved_trade_limit_zar is not None else None,
             "monthlyTradeLimitZar": str(r.monthly_trade_limit_zar) if r.monthly_trade_limit_zar is not None else None,
             "annualSdaUsedZar": str(r.annual_sda_used_zar)} for r, name, email, biz in rows]


@router.get("/subjects/{record_id}")
async def get_subject(record_id: str, _=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    import uuid

    from app.models.trade_compliance import KycKybRecord
    from app.trade_compliance import profile

    try:
        rec = await db.get(KycKybRecord, uuid.UUID(record_id))
    except ValueError:
        rec = None
    if rec is None:
        raise ApiError("Record not found", status_code=404)
    return await profile.as_dict(db, rec, admin=True)


@router.patch("/subjects/{record_id}")
async def update_subject(record_id: str, body: dict, ctx: AdminContext = Depends(require("compliance.manage")),
                         db: AsyncSession = Depends(get_db)) -> dict:
    from app.trade_compliance import profile

    rec = await profile.admin_update(db, record_id, body, by=_who(ctx)[0])
    return await profile.as_dict(db, rec, admin=True)


@router.post("/beneficial-owners/{owner_id}/verify")
async def verify_owner(owner_id: str, body: dict, _=Depends(require("compliance.manage")),
                       db: AsyncSession = Depends(get_db)) -> dict:
    from app.trade_compliance import profile

    return profile.owner_dict(await profile.verify_owner(db, owner_id, body), full_id=True)


@router.get("/trade-payments")
async def list_trade_payments(status: str | None = Query(default=None), kind: str | None = Query(default=None),
                              corridor: str | None = Query(default=None), bop_code: str | None = Query(default=None),
                              period_start: date | None = Query(default=None), period_end: date | None = Query(default=None),
                              _=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from datetime import UTC, datetime, time, timedelta

    from app.trade_compliance import payments

    start = datetime.combine(period_start, time.min, UTC) if period_start else None
    end = datetime.combine(period_end + timedelta(days=1), time.min, UTC) if period_end else None
    return await payments.listing(db, status=status, kind=kind, corridor=corridor, bop_code=bop_code, start=start, end=end)


@router.get("/trade-payments/{tp_id}")
async def get_trade_payment(tp_id: str, _=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    from app.trade_compliance import payments

    return await payments.as_dict(db, await payments.get(db, tp_id), events=True)


class TradeDecisionIn(CamelModel):
    decision: str
    note: str


@router.post("/trade-payments/{tp_id}/decision")
async def decide_trade_payment(tp_id: str, body: TradeDecisionIn,
                               ctx: AdminContext = Depends(require("compliance.manage")),
                               db: AsyncSession = Depends(get_db)) -> dict:
    from app.trade_compliance import payments

    tp = await payments.review(db, tp_id, decision=body.decision, note=body.note, by=_who(ctx)[0])
    return await payments.as_dict(db, tp, events=True)


class DocReviewIn(CamelModel):
    status: str
    note: str | None = None


@router.post("/trade-documents/{doc_id}/review")
async def review_trade_document(doc_id: str, body: DocReviewIn, ctx: AdminContext = Depends(require("compliance.manage")),
                                db: AsyncSession = Depends(get_db)) -> dict:
    from app.trade_compliance import documents

    return documents.as_dict(await documents.review(db, doc_id, status=body.status, note=body.note, by=_who(ctx)[0]))


@router.post("/trade-documents/{doc_id}/view")
async def view_trade_document(doc_id: str, _=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> dict:
    """A 2-minute link to the file (POST, so the admin audit log records who opened it)."""
    from app.trade_compliance import documents

    return {"url": await documents.signed_link(db, doc_id), "expiresIn": 120}


@router.get("/bop-codes")
async def list_bop_codes(_=Depends(require("compliance.view")), db: AsyncSession = Depends(get_db)) -> list[dict]:
    from sqlalchemy import select

    from app.models.trade_compliance import BopCode

    return [{"code": b.code, "description": b.description, "direction": b.direction, "advanceImport": b.advance_import,
             "verified": b.verified, "verifiedBy": b.verified_by, "active": b.active}
            for b in (await db.execute(select(BopCode).order_by(BopCode.code))).scalars()]


class BopIn(CamelModel):
    code: str
    description: str
    direction: str = "outward"
    advance_import: bool = False
    verified: bool = False
    active: bool = True


@router.put("/bop-codes")
async def upsert_bop_code(body: BopIn, ctx: AdminContext = Depends(require("compliance.manage")),
                          db: AsyncSession = Depends(get_db)) -> dict:
    from app.models.trade_compliance import BopCode

    code = body.code.strip()
    if not code or len(code) > 10 or not body.description.strip():
        raise ApiError("A BoP category needs its code and description from the BoP reporting manual")
    if body.direction not in ("outward", "inward"):
        raise ApiError("direction is outward or inward")
    row = await db.get(BopCode, code) or BopCode(code=code)
    row.description, row.direction, row.advance_import = body.description.strip()[:300], body.direction, body.advance_import
    row.active = body.active
    if body.verified and not row.verified:
        row.verified, row.verified_by = True, _who(ctx)[0]
    elif not body.verified:
        row.verified, row.verified_by = False, None
    db.add(row)
    await db.flush()
    return {"code": row.code, "verified": row.verified}


class BundleIn(CamelModel):
    period_start: date
    period_end: date
    corridor: str | None = None
    bop_code: str | None = None
    risk_rating: str | None = None
    tier: int | None = None
    trade_status: str | None = None


@router.post("/exports/audit-bundle")
async def audit_bundle(body: BundleIn, ctx: AdminContext = Depends(require("compliance.manage")),
                       db: AsyncSession = Depends(get_db)) -> Response:
    by, name = _who(ctx)
    data, export = await exports.audit_bundle(db, body.period_start, body.period_end, by=by, by_name=name,
                                              corridor=body.corridor or None, bop_code=body.bop_code or None,
                                              risk=body.risk_rating or None, tier=body.tier,
                                              trade_status=body.trade_status or None)
    return _zip_response(data, f"bukkapay-fic-sarb-audit-bundle-{body.period_start}-{body.period_end}.zip", export)


def _pdf_response(data: bytes, name: str, export) -> Response:
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "X-Export-Id": str(export.id),
        "X-Manifest-Sha256": export.manifest_sha256, "Cache-Control": "no-store",
        "Access-Control-Expose-Headers": "X-Export-Id, X-Manifest-Sha256, Content-Disposition"})


@router.post("/exports/rmcp")
async def rmcp_pdf(ctx: AdminContext = Depends(require("compliance.manage")), db: AsyncSession = Depends(get_db)) -> Response:
    from app.compliance import governance_docs

    by, name = _who(ctx)
    data, filename, export = await governance_docs.rmcp(db, by=by, by_name=name)
    return _pdf_response(data, filename, export)


@router.post("/exports/popia-paia-pack")
async def popia_paia_pdf(ctx: AdminContext = Depends(require("compliance.manage")),
                         db: AsyncSession = Depends(get_db)) -> Response:
    from app.compliance import governance_docs

    by, name = _who(ctx)
    data, filename, export = await governance_docs.popia_paia_pack(db, by=by, by_name=name)
    return _pdf_response(data, filename, export)
