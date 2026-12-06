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
