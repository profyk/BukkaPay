"""Admin: sponsor-bank rail (Treasury → Bank payments). BukkaPay's accounts at its bank(s), ISO 20022 payment files
for bank payouts, and the bank's status reports / statements imported back (app.banking). Creating a file, importing
a bank file and changing an account need the danger code (app.governance.danger)."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.admin.deps import AdminContext, require
from app.banking import iso20022 as iso
from app.banking import service
from app.core.errors import ApiError
from app.db.deps import get_db
from app.governance import audit
from app.models.bank_rail import ACCOUNT_PURPOSES, BankAccount, BankFileImport, BankPaymentFile
from app.models.payouts import Payout
from app.models.platform import Custodian
from app.payouts import rails
from app.schemas.base import CamelModel

router = APIRouter(prefix="/bank-rail", tags=["admin-bank-rail"])


def _who(ctx: AdminContext) -> str:
    return ctx.admin.email if ctx.admin else "master_key"


def _uuid(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ApiError(f"{what} not found", status_code=404) from None


def _account(a: BankAccount, custodian: Custodian | None) -> dict:
    return {"id": str(a.id), "custodianId": str(a.custodian_id), "bank": custodian.name if custodian else None,
            "purpose": a.purpose, "currency": a.currency, "accountName": a.account_name,
            "accountNumber": a.account_number, "bankBic": a.bank_bic, "branchCode": a.branch_code,
            "countryCode": a.country_code, "status": a.status, "createdAt": a.created_at.isoformat()}


def _file(f: BankPaymentFile) -> dict:
    return {"id": str(f.id), "messageId": f.message_id, "currency": f.currency, "payoutCount": f.payout_count,
            "controlSum": f"{f.control_sum:.2f}", "status": f.status, "createdBy": f.created_by,
            "createdAt": f.created_at.isoformat(), "bankAccountId": str(f.bank_account_id),
            "downloadedAt": f.downloaded_at.isoformat() if f.downloaded_at else None,
            "statusReportedAt": f.status_reported_at.isoformat() if f.status_reported_at else None}


def _import(i: BankFileImport) -> dict:
    return {"id": str(i.id), "kind": i.kind, "messageId": i.message_id, "summary": i.summary,
            "importedBy": i.imported_by, "createdAt": i.created_at.isoformat(),
            "statementDate": i.statement_date.date().isoformat() if i.statement_date else None}


@router.get("/overview")
async def overview(_=Depends(require("reconciliation.view")), db: AsyncSession = Depends(get_db)) -> dict:
    accounts = (await db.execute(select(BankAccount, Custodian).join(Custodian, Custodian.id == BankAccount.custodian_id)
                                 .order_by(BankAccount.country_code, BankAccount.currency))).all()
    files = (await db.execute(select(BankPaymentFile).order_by(BankPaymentFile.created_at.desc()).limit(50))).scalars()
    imports = (await db.execute(select(BankFileImport).order_by(BankFileImport.created_at.desc()).limit(50))).scalars()
    return {"enabledCountries": sorted(rails.bank_rail_countries()), "waiting": await service.waiting(db),
            "accounts": [_account(a, c) for a, c in accounts], "files": [_file(f) for f in files],
            "imports": [_import(i) for i in imports]}


class AccountIn(CamelModel):
    custodian_id: str
    purpose: str
    currency: str = Field(min_length=3, max_length=3)
    account_name: str = Field(min_length=2, max_length=140)
    account_number: str = Field(min_length=4, max_length=40)
    bank_bic: str | None = None
    branch_code: str | None = Field(default=None, max_length=20)
    country_code: str = Field(min_length=2, max_length=2)


@router.post("/accounts", status_code=201)
async def add_account(body: AccountIn, ctx: AdminContext = Depends(require("network.manage")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    custodian = await db.get(Custodian, _uuid(body.custodian_id, "Bank"))
    if custodian is None:
        raise ApiError("Bank not found (add it under Network → Custodians first)", status_code=404)
    if body.purpose not in ACCOUNT_PURPOSES:
        raise ApiError(f"Purpose must be one of {', '.join(ACCOUNT_PURPOSES)}")
    bic = (body.bank_bic or "").strip().upper() or None
    if bic and not iso.BIC_RE.match(bic):
        raise ApiError("That isn't a valid BIC (8 or 11 characters)")
    if not bic and not (body.branch_code or "").strip():
        raise ApiError("A BIC or a branch / clearing code is needed")
    number = body.account_number.replace(" ", "").upper()
    if (await db.execute(select(BankAccount.id).where(BankAccount.account_number == number,
                                                      BankAccount.currency == body.currency.upper()))).first():
        raise ApiError("That account is already registered", status_code=409)
    a = BankAccount(custodian_id=custodian.id, purpose=body.purpose, currency=body.currency.upper(),
                    account_name=body.account_name.strip(), account_number=number, bank_bic=bic,
                    branch_code=(body.branch_code or "").strip() or None, country_code=body.country_code.upper())
    db.add(a)
    await db.flush()
    await audit.record(db, actor_type="admin", actor_id=str(ctx.admin.id) if ctx.admin else None, actor_email=_who(ctx),
                       action="bank_account.add", target_type="bank_account", target_id=str(a.id),
                       details={"bank": custodian.name, "purpose": a.purpose, "currency": a.currency,
                                "account": a.account_number[-4:]})
    return _account(a, custodian)


class AccountPatch(CamelModel):
    status: str = Field(pattern="^(active|inactive)$")


@router.patch("/accounts/{account_id}")
async def set_account_status(account_id: str, body: AccountPatch, ctx: AdminContext = Depends(require("network.manage")),
                             db: AsyncSession = Depends(get_db)) -> dict:
    a = await db.get(BankAccount, _uuid(account_id, "Account"))
    if a is None:
        raise ApiError("Account not found", status_code=404)
    a.status = body.status
    await audit.record(db, actor_type="admin", actor_id=str(ctx.admin.id) if ctx.admin else None, actor_email=_who(ctx),
                       action="bank_account.status", target_type="bank_account", target_id=str(a.id),
                       details={"status": body.status})
    await db.flush()
    return _account(a, await db.get(Custodian, a.custodian_id))


class FileIn(CamelModel):
    currency: str = Field(min_length=3, max_length=3)
    account_id: str | None = None
    execution_date: date | None = None


@router.post("/files", status_code=201)
async def create_file(body: FileIn, ctx: AdminContext = Depends(require("reconciliation.run")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    f = await service.create_file(db, currency=body.currency, by=_who(ctx), account_id=body.account_id,
                                  execution_date=body.execution_date)
    return _file(f)


@router.get("/files/{file_id}")
async def file_detail(file_id: str, _=Depends(require("reconciliation.view")), db: AsyncSession = Depends(get_db)) -> dict:
    f = await db.get(BankPaymentFile, _uuid(file_id, "File"))
    if f is None:
        raise ApiError("File not found", status_code=404)
    payouts = (await db.execute(select(Payout).where(Payout.bank_file_id == f.id).order_by(Payout.reference))).scalars()
    return {**_file(f), "payouts": [{"id": str(p.id), "reference": p.reference, "status": p.status,
                                     "amount": f"{service.payouts._dec(p.receive_amount, p.receive_currency):.2f}",
                                     "failureReason": p.failure_reason} for p in payouts]}


@router.get("/files/{file_id}/xml")
async def download_file(file_id: str, ctx: AdminContext = Depends(require("reconciliation.run")),
                        db: AsyncSession = Depends(get_db)) -> Response:
    f = await db.get(BankPaymentFile, _uuid(file_id, "File"))
    if f is None:
        raise ApiError("File not found", status_code=404)
    from datetime import UTC, datetime

    if f.downloaded_at is None:
        f.downloaded_at = datetime.now(UTC)
    await audit.record(db, actor_type="admin", actor_id=str(ctx.admin.id) if ctx.admin else None, actor_email=_who(ctx),
                       action="bank_file.download", target_type="bank_payment_file", target_id=str(f.id), details={})
    await db.flush()
    return Response(content=f.xml.encode("utf-8"), media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{f.message_id}.xml"',
                             "Cache-Control": "no-store"})


class ImportIn(CamelModel):
    kind: str = Field(pattern="^(pain002|camt053)$")
    xml: str = Field(min_length=20, max_length=iso.MAX_BYTES)


@router.post("/imports", status_code=201)
async def import_file(body: ImportIn, ctx: AdminContext = Depends(require("reconciliation.run")),
                      db: AsyncSession = Depends(get_db)) -> dict:
    data = body.xml.encode("utf-8")
    rec = await (service.import_pain002 if body.kind == "pain002" else service.import_camt053)(db, data, by=_who(ctx))
    return _import(rec)


@router.get("/imports")
async def list_imports(limit: int = Query(default=50, le=200), _=Depends(require("reconciliation.view")),
                       db: AsyncSession = Depends(get_db)) -> list[dict]:
    rows = (await db.execute(select(BankFileImport).order_by(BankFileImport.created_at.desc()).limit(limit))).scalars()
    return [_import(i) for i in rows]
