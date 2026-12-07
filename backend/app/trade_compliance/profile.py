"""Progressive KYC / KYB tiers, pre-approved corporate trade limits and SARB allowances (kyc_kyb_records).

Tier 1  Individual basic       identity verified (ID / passport number + selfie)        local wallet + trade payments
                                                                                         up to TIER1 daily / monthly
Tier 2  Individual full /      Tier 1 + liveness (Smile ID) + verified residential        cross-border, within the SARB
        sole trader            address + verified source of funds                         single discretionary allowance
                                                                                          (SDA); a verified SARS TCS PIN
                                                                                          adds the foreign investment
                                                                                          allowance (FIA)
Tier 3  Verified trade         KYB approved + CIPC registration (verified) + SARS tax     trade at any size; repeat trades
        business               number + bank proof + beneficial owners registered and     within the officer's pre-approved
                               screened                                                   limits are approved instantly
The tier is always recomputed from the evidence; nobody sets it by hand. Limits are never hard blocks: above them
a payment goes to the compliance officer (app.trade_compliance.payments).
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import crypto
from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.enums import KycStatus
from app.models.merchant import Merchant
from app.models.trade_compliance import BeneficialOwner, KycKybRecord, TradeDocument
from app.models.user import User

EXECUTED = ("approved", "held_in_escrow", "released_on_milestone", "completed")


async def for_user(db: AsyncSession, user: User, *, lock: bool = False) -> KycKybRecord:
    q = select(KycKybRecord).where(KycKybRecord.user_id == user.id)
    rec = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if rec is None:
        rec = KycKybRecord(subject_type="user", user_id=user.id)
        db.add(rec)
        await db.flush()
    await recompute(db, rec)
    return rec


async def for_merchant(db: AsyncSession, merchant: Merchant, *, lock: bool = False) -> KycKybRecord:
    q = select(KycKybRecord).where(KycKybRecord.merchant_id == merchant.id)
    rec = (await db.execute(q.with_for_update() if lock else q)).scalar_one_or_none()
    if rec is None:
        rec = KycKybRecord(subject_type="merchant", merchant_id=merchant.id)
        db.add(rec)
        await db.flush()
    await recompute(db, rec)
    return rec


async def _screening(db: AsyncSession, *, user_id=None, merchant_id=None) -> str:
    from app.models.platform import ScreeningResult

    q = select(ScreeningResult.status).order_by(ScreeningResult.created_at.desc()).limit(1)
    q = q.where(ScreeningResult.user_id == user_id) if user_id else q.where(ScreeningResult.merchant_id == merchant_id)
    status = (await db.execute(q)).scalar_one_or_none()
    return status if status in ("clear", "potential_match", "match") else "not_screened"


async def owners(db: AsyncSession, merchant_id: uuid.UUID) -> list[BeneficialOwner]:
    return list((await db.execute(select(BeneficialOwner).where(
        BeneficialOwner.merchant_id == merchant_id, BeneficialOwner.removed_at.is_(None))
        .order_by(BeneficialOwner.ownership_percent.desc()))).scalars())


async def recompute(db: AsyncSession, rec: KycKybRecord) -> list[str]:
    """Set the tier from the evidence; returns what's missing for the next tier."""
    missing: list[str] = []
    if rec.subject_type == "user":
        from app.kyc import records

        user = await db.get(User, rec.user_id) if rec.user_id else None
        sub = await records.latest(db, user.id) if user else None
        verified = bool(user and user.kyc_status == KycStatus.APPROVED)
        rec.id_verification_status = "verified" if verified else (user.kyc_status.value if user else "pending")
        live = bool(sub and sub.method == "smileid" and sub.status == "approved")
        rec.liveness_status = "passed" if live else "not_done"
        rec.screening_status = await _screening(db, user_id=rec.user_id)
        if not verified:
            missing.append("Verify your identity (ID or passport and a selfie)")
            rec.tier = 0
        else:
            rec.tier = 1
            if not live:
                missing.append("Verify with a live face scan (Smile ID)")
            if not rec.address_verified_at:
                missing.append("Residential address with proof, verified by BukkaPay")
            if not rec.source_of_funds_verified_at:
                missing.append("Source of funds, verified by BukkaPay")
            if live and rec.address_verified_at and rec.source_of_funds_verified_at:
                rec.tier = 2
    else:
        merchant = await db.get(Merchant, rec.merchant_id)
        rec.screening_status = await _screening(db, merchant_id=rec.merchant_id)
        kyb = bool(merchant and merchant.kyb_status == "approved")
        rec.id_verification_status = "verified" if kyb else (merchant.kyb_status if merchant else "pending")
        bos = await owners(db, merchant.id) if merchant else []
        checks = [(kyb, "Business verification (KYB) approved"),
                  (bool(rec.cipc_verified_at), "CIPC registration verified"),
                  (bool(rec.sars_tax_number), "SARS income tax number"),
                  (bool(rec.bank_proof_document_id), "Proof of the company bank account"),
                  (bool(bos), "Beneficial owners registered"),
                  (bool(bos) and all(b.screening_status == "clear" and b.verified_at for b in bos),
                   "Every beneficial owner verified and screened clear")]
        missing = [label for ok, label in checks if not ok]
        rec.tier = 3 if not missing else 0
    rec.updated_at = datetime.now(UTC)
    await db.flush()
    return missing


# ─── allowances (individuals, cross-border) ────────────────────────────────


def _roll_year(rec: KycKybRecord) -> None:
    year = datetime.now(UTC).year
    if rec.allowance_year != year:
        rec.allowance_year, rec.annual_sda_used_zar, rec.annual_fia_used_zar = year, Decimal(0), Decimal(0)


def tcs_valid(rec: KycKybRecord) -> bool:
    return bool(rec.tcs_pin_verified_at and (rec.tcs_pin_expires_on is None or rec.tcs_pin_expires_on >= date.today()))


def allowance_for(rec: KycKybRecord, amount_zar: Decimal) -> tuple[str | None, str | None]:
    """Which allowance covers this transfer: ("sda" | "fia", None) or (None, why it isn't covered)."""
    s = get_settings()
    _roll_year(rec)
    if rec.annual_sda_used_zar + amount_zar <= s.sarb_sda_zar:
        return "sda", None
    if not tcs_valid(rec):
        return None, (f"Exceeds the R{s.sarb_sda_zar:,.0f} single discretionary allowance for this year: a verified "
                      "SARS Tax Compliance Status PIN is needed for more")
    if rec.annual_fia_used_zar + amount_zar <= s.sarb_fia_zar:
        return "fia", None
    return None, f"Exceeds the R{s.sarb_fia_zar:,.0f} foreign investment allowance: needs SARB approval via the bank"


def use_allowance(rec: KycKybRecord, kind: str, amount_zar: Decimal) -> None:
    _roll_year(rec)
    if kind == "sda":
        rec.annual_sda_used_zar += amount_zar
    elif kind == "fia":
        rec.annual_fia_used_zar += amount_zar


async def month_to_date_zar(db: AsyncSession, *, user_id=None, merchant_id=None) -> Decimal:
    from app.models.trade_compliance import TradePayment

    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    q = select(func.coalesce(func.sum(TradePayment.amount_zar), 0)).where(
        TradePayment.status.in_(EXECUTED), TradePayment.created_at >= start)
    q = q.where(TradePayment.payer_merchant_id == merchant_id) if merchant_id else \
        q.where(TradePayment.payer_user_id == user_id, TradePayment.payer_merchant_id.is_(None))
    return Decimal((await db.execute(q)).scalar_one())


async def day_to_date_zar(db: AsyncSession, user_id) -> Decimal:
    from app.models.trade_compliance import TradePayment

    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    q = select(func.coalesce(func.sum(TradePayment.amount_zar), 0)).where(
        TradePayment.status.in_(EXECUTED), TradePayment.created_at >= start, TradePayment.payer_user_id == user_id,
        TradePayment.payer_merchant_id.is_(None))
    return Decimal((await db.execute(q)).scalar_one())


# ─── evidence the customer provides, verified by the compliance team ───────


async def _own_doc(db: AsyncSession, user_id, doc_id: str | None, kind: str) -> TradeDocument | None:
    if not doc_id:
        return None
    try:
        doc = await db.get(TradeDocument, uuid.UUID(doc_id))
    except ValueError:
        doc = None
    if doc is None or doc.user_id != user_id or doc.storage_ref is None:
        raise ApiError("That document wasn't found among your uploads", status_code=404)
    doc.kind = doc.kind or kind
    return doc


async def submit_address(db: AsyncSession, user: User, *, address: str, document_id: str | None) -> KycKybRecord:
    rec = await for_user(db, user, lock=True)
    if len(address.strip()) < 10:
        raise ApiError("Enter your full residential address")
    doc = await _own_doc(db, user.id, document_id, "proof_of_address")
    if doc is None:
        raise ApiError("Add a proof of address (a utility bill or bank statement, not older than 3 months)")
    rec.residential_address_enc, rec.address_document_id, rec.address_verified_at = \
        crypto.encrypt(address.strip()), doc.id, None
    await recompute(db, rec)
    return rec


async def submit_source_of_funds(db: AsyncSession, user: User, *, description: str,
                                 document_id: str | None) -> KycKybRecord:
    rec = await for_user(db, user, lock=True)
    if len(description.strip()) < 10:
        raise ApiError("Describe where your money comes from (salary, business income, sale of assets…)")
    doc = await _own_doc(db, user.id, document_id, "source_of_funds")
    rec.source_of_funds, rec.source_of_funds_verified_at = description.strip()[:2000], None
    rec.source_of_funds_document_id = doc.id if doc else None
    await recompute(db, rec)
    return rec


async def submit_tcs_pin(db: AsyncSession, user: User, *, pin: str, expires_on: str | None,
                         document_id: str | None) -> KycKybRecord:
    rec = await for_user(db, user, lock=True)
    clean = "".join(ch for ch in pin if ch.isalnum()).upper()
    if not 8 <= len(clean) <= 20:
        raise ApiError("Enter the Tax Compliance Status PIN exactly as SARS issued it")
    await _own_doc(db, user.id, document_id, "tcs_pin")
    rec.tcs_pin_enc, rec.tcs_pin_verified_at = crypto.encrypt(clean), None
    rec.tcs_pin_expires_on = date.fromisoformat(expires_on) if expires_on else None
    await db.flush()
    return rec


async def submit_business(db: AsyncSession, merchant: Merchant, user: User, body: dict) -> KycKybRecord:
    rec = await for_merchant(db, merchant, lock=True)
    for key, attr in (("cipcRegistrationNumber", "cipc_registration_number"), ("sarsTaxNumber", "sars_tax_number"),
                      ("sarsCustomsCode", "sars_customs_code")):
        if key in body:
            val = (body[key] or "").strip().upper()[:30] or None
            if attr == "cipc_registration_number" and val != rec.cipc_registration_number:
                rec.cipc_verified_at = None
            setattr(rec, attr, val)
    if body.get("bankProofDocumentId"):
        doc = await _own_doc(db, user.id, body["bankProofDocumentId"], "bank_proof")
        rec.bank_proof_document_id = doc.id if doc else None
    await recompute(db, rec)
    return rec


async def add_owner(db: AsyncSession, merchant: Merchant, user: User, body: dict) -> BeneficialOwner:
    pct = Decimal(str(body.get("ownershipPercent") or "0"))
    threshold = get_settings().beneficial_ownership_threshold_percent
    if body.get("controlType", "shareholding") == "shareholding" and pct < threshold:
        raise ApiError(f"Register owners holding {threshold}% or more (or who control the business another way)")
    if not (body.get("fullName") or "").strip() or not (body.get("idNumber") or "").strip():
        raise ApiError("Enter the owner's full name and ID or passport number")
    doc = await _own_doc(db, user.id, body.get("idDocumentId"), "director_id")
    bo = BeneficialOwner(merchant_id=merchant.id, full_name=body["fullName"].strip()[:200],
                         id_type=body.get("idType") or "national_id",
                         id_number_enc=crypto.encrypt(body["idNumber"].strip()),
                         nationality=(body.get("nationality") or "ZA").upper()[:2], ownership_percent=pct,
                         control_type=body.get("controlType") or "shareholding",
                         is_director=bool(body.get("isDirector")), id_document_id=doc.id if doc else None)
    db.add(bo)
    await db.flush()
    await for_merchant(db, merchant)
    return bo


def owner_dict(b: BeneficialOwner, *, full_id: bool = False) -> dict:
    number = crypto.decrypt(b.id_number_enc) or ""
    return {"id": str(b.id), "fullName": b.full_name, "idType": b.id_type,
            "idNumber": number if full_id else f"••••{number[-4:]}", "nationality": b.nationality,
            "ownershipPercent": str(b.ownership_percent), "controlType": b.control_type, "isDirector": b.is_director,
            "isPep": b.is_pep, "screeningStatus": b.screening_status,
            "verifiedAt": b.verified_at.isoformat() if b.verified_at else None}


async def as_dict(db: AsyncSession, rec: KycKybRecord, *, admin: bool = False) -> dict:
    s = get_settings()
    missing = await recompute(db, rec)
    _roll_year(rec)
    out: dict = {
        "id": str(rec.id), "subjectType": rec.subject_type, "userId": str(rec.user_id) if rec.user_id else None,
        "merchantId": str(rec.merchant_id) if rec.merchant_id else None, "tier": rec.tier, "nextTierNeeds": missing,
        "idVerificationStatus": rec.id_verification_status, "livenessStatus": rec.liveness_status,
        "addressVerified": bool(rec.address_verified_at), "addressSubmitted": bool(rec.residential_address_enc),
        "sourceOfFundsVerified": bool(rec.source_of_funds_verified_at),
        "sourceOfFundsSubmitted": bool(rec.source_of_funds), "tcsPinVerified": tcs_valid(rec),
        "tcsPinSubmitted": bool(rec.tcs_pin_enc), "sarsTaxNumber": rec.sars_tax_number,
        "sarsCustomsCode": rec.sars_customs_code, "cipcRegistrationNumber": rec.cipc_registration_number,
        "cipcVerified": bool(rec.cipc_verified_at), "bankProofProvided": bool(rec.bank_proof_document_id),
        "preApprovedTradeLimitZar": str(rec.pre_approved_trade_limit_zar) if rec.pre_approved_trade_limit_zar is not None else None,
        "monthlyTradeLimitZar": str(rec.monthly_trade_limit_zar) if rec.monthly_trade_limit_zar is not None else None,
        "annualSdaUsedZar": str(rec.annual_sda_used_zar), "annualFiaUsedZar": str(rec.annual_fia_used_zar),
        "sdaLimitZar": str(s.sarb_sda_zar), "fiaLimitZar": str(s.sarb_fia_zar),
        "tier1DailyLimitZar": str(s.tier1_daily_limit_zar), "tier1MonthlyLimitZar": str(s.tier1_monthly_limit_zar),
        "screeningStatus": rec.screening_status, "riskRating": rec.risk_rating,
    }
    if rec.subject_type == "merchant":
        out["beneficialOwners"] = [owner_dict(b, full_id=admin) for b in await owners(db, rec.merchant_id)]             if rec.merchant_id else []
    if admin:
        out.update({"riskReason": rec.risk_reason, "sourceOfFunds": rec.source_of_funds,
                    "residentialAddress": crypto.decrypt(rec.residential_address_enc) if rec.residential_address_enc else None,
                    "limitsSetBy": rec.limits_set_by,
                    "limitsSetAt": rec.limits_set_at.isoformat() if rec.limits_set_at else None,
                    "documents": {"address": str(rec.address_document_id) if rec.address_document_id else None,
                                  "sourceOfFunds": str(rec.source_of_funds_document_id) if rec.source_of_funds_document_id else None,
                                  "bankProof": str(rec.bank_proof_document_id) if rec.bank_proof_document_id else None}})
    return out


async def admin_update(db: AsyncSession, record_id: str, body: dict, *, by: str) -> KycKybRecord:
    try:
        rec = await db.get(KycKybRecord, uuid.UUID(record_id), with_for_update=True)
    except ValueError:
        rec = None
    if rec is None:
        raise ApiError("Record not found", status_code=404)
    now = datetime.now(UTC)
    limits = {"preApprovedTradeLimitZar": "pre_approved_trade_limit_zar", "monthlyTradeLimitZar": "monthly_trade_limit_zar"}
    if any(k in body for k in limits):
        await recompute(db, rec)
        if rec.tier != 3:
            raise ApiError("Pre-approved trade limits are for verified (Tier 3) businesses only", status_code=409)
        for key, attr in limits.items():
            if key in body:
                setattr(rec, attr, Decimal(str(body[key])) if body[key] not in (None, "") else None)
        if rec.pre_approved_trade_limit_zar and rec.monthly_trade_limit_zar and \
                rec.monthly_trade_limit_zar < rec.pre_approved_trade_limit_zar:
            raise ApiError("The monthly limit can't be below the per-trade limit")
        rec.limits_set_by, rec.limits_set_at = by[:80], now
    if body.get("riskRating"):
        if body["riskRating"] not in ("low", "medium", "high"):
            raise ApiError("Risk rating is low, medium or high")
        if not (body.get("riskReason") or "").strip():
            raise ApiError("Give the reason for the risk rating")
        rec.risk_rating, rec.risk_reason = body["riskRating"], body["riskReason"].strip()[:2000]
    flags = {"verifyAddress": ("address_verified_at", "residential_address_enc"),
             "verifySourceOfFunds": ("source_of_funds_verified_at", "source_of_funds"),
             "verifyTcsPin": ("tcs_pin_verified_at", "tcs_pin_enc"),
             "verifyCipc": ("cipc_verified_at", "cipc_registration_number")}
    for key, (attr, needs) in flags.items():
        if key in body:
            if body[key] and not getattr(rec, needs):
                raise ApiError("Nothing has been submitted to verify yet", status_code=409)
            setattr(rec, attr, now if body[key] else None)
    await recompute(db, rec)
    return rec


async def verify_owner(db: AsyncSession, owner_id: str, body: dict) -> BeneficialOwner:
    try:
        bo = await db.get(BeneficialOwner, uuid.UUID(owner_id), with_for_update=True)
    except ValueError:
        bo = None
    if bo is None or bo.removed_at is not None:
        raise ApiError("Owner not found", status_code=404)
    if body.get("screeningStatus"):
        if body["screeningStatus"] not in ("not_screened", "clear", "potential_match", "match"):
            raise ApiError("Unknown screening status")
        bo.screening_status = body["screeningStatus"]
    if "isPep" in body:
        bo.is_pep = bool(body["isPep"])
    if body.get("verified"):
        bo.verified_at = datetime.now(UTC)
    rec = (await db.execute(select(KycKybRecord).where(KycKybRecord.merchant_id == bo.merchant_id))).scalar_one_or_none()
    if rec is not None:
        await recompute(db, rec)
        if bo.is_pep or bo.screening_status in ("potential_match", "match"):
            rec.risk_rating, rec.risk_reason = "high", f"Beneficial owner {bo.full_name}: PEP or screening match"
    await db.flush()
    return bo
