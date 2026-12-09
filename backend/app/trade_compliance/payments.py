"""Trade payments: the compliance gate in front of the existing payment flows. Large payments are never hard-blocked:
they either pass automatically or wait for the compliance officer.

    create  domestic      pay a BukkaPay supplier's trade invoice (app.trade.service): instant, or into escrow
            cross_border  confirm a transfer-abroad quote (app.payouts.service) with a SARB BoP category
    evaluate
      1. documents       commercial / pro-forma invoice always; BoP code for cross-border; source of funds when the
                         payer is new to high-value trade, high risk, or above their pre-approved limit
      2. route           auto  — Tier 3 business, repeat beneficiary, within pre-approved per-trade and monthly limits;
                                 or an individual within their tier / SARB allowance and below the EDD threshold
                         edd   — everything else (PENDING_EDD_REVIEW): over-limit, first-time high value, high risk,
                                 screening hit, allowance exceeded, Tier 1 over its limits
      3. AML             a sanctions / PEP screening hit flags the payment and opens an aml_alerts entry (possible STR)
    execute (auto, or after the officer approves): the existing flow runs inside a savepoint; a failure (e.g. funds)
            marks the payment failed and leaves no partial booking
    escrow  HELD_IN_ESCROW → RELEASED_ON_MILESTONE follows the escrow contract (buyer confirms, auto-release, admin)
    customs advance import payments get awaited bill-of-lading/airway-bill and SARS SAD 500 documents with a due date
Every step is a trade_payment_events row (append-only); the officer's decision, time and note can't be changed.
"""
from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.models.merchant import Merchant
from app.models.trade_compliance import (
    BopCode,
    KycKybRecord,
    TradeDocument,
    TradePayment,
    TradePaymentEvent,
)
from app.models.user import User
from app.trade_compliance import documents, profile

INVOICE_KINDS = ("commercial_invoice", "proforma_invoice")
OPEN = ("pending_documents", "pending_edd_review")


def _ref() -> str:
    return f"TRD-{datetime.now(UTC):%y%m%d}-{secrets.token_hex(3).upper()}"


async def _event(db: AsyncSession, tp: TradePayment, event: str, actor: str, **details) -> None:
    db.add(TradePaymentEvent(trade_payment_id=tp.id, event=event, actor=actor[:80], details=details))
    await db.flush()


async def _zar(db: AsyncSession, amount: Decimal, currency: str) -> Decimal:
    if currency.upper() == "ZAR":
        return amount
    from app.network.settlement import rate

    r = await rate(db, currency.upper(), "ZAR")
    if r is None:
        raise ApiError(f"No {currency}→ZAR rate available to assess this payment; try again later", status_code=503)
    return (amount * r).quantize(Decimal("0.01"))


async def _payer_merchant(db: AsyncSession, user: User, merchant_id: str | None) -> Merchant | None:
    if not merchant_id:
        return None
    try:
        m = await db.get(Merchant, uuid.UUID(merchant_id))
    except ValueError:
        m = None
    if m is None or m.user_id != user.id:
        raise ApiError("Business not found", status_code=404)
    return m


async def create(db: AsyncSession, user: User, body: dict) -> TradePayment:
    kind = body.get("kind")
    if kind not in ("domestic", "cross_border"):
        raise ApiError("kind is domestic or cross_border")
    settlement = body.get("settlement") or "instant"
    if settlement not in ("instant", "escrow"):
        raise ApiError("settlement is instant or escrow")
    if not body.get("fromCardId"):
        raise ApiError("Choose the wallet to pay from")
    try:
        card_id = uuid.UUID(str(body["fromCardId"]))
    except ValueError as e:
        raise ApiError("Unknown wallet") from e
    from app.models.wallet import WalletCard

    card = await db.get(WalletCard, card_id)
    if card is None or card.user_id != user.id:
        raise ApiError("Wallet not found", status_code=404)
    merchant = await _payer_merchant(db, user, body.get("payerMerchantId"))
    rec = await (profile.for_merchant(db, merchant) if merchant else profile.for_user(db, user))
    originator = {"name": (merchant.business_name if merchant else (user.kyc_full_name or user.name)),
                  "type": "business" if merchant else "individual", "user_id": str(user.id),
                  "merchant_id": str(merchant.id) if merchant else None, "wallet_id": user.wallet_id,
                  "country": user.residence_country, "registration": rec.cipc_registration_number}
    tp = TradePayment(reference=_ref(), payer_user_id=user.id, payer_merchant_id=merchant.id if merchant else None,
                      kind=kind, settlement=settlement, from_card_id=card_id, purpose=(body.get("purpose") or "")[:500] or None,
                      originator_details=originator, status="pending_documents", route_reasons=[],
                      required_documents=[], aml_flag_status="clear")
    if kind == "domestic":
        from app.trade import service as trade

        invoice = await trade.get_invoice(db, str(body.get("tradeInvoiceReference") or ""))
        trade._payable(invoice, "escrow" if settlement == "escrow" else "instant")  # same checks the payment runs
        await trade._parties(db, user.id, invoice)  # frozen account, own invoice, invoice addressed to someone else
        supplier = await db.get(Merchant, invoice.merchant_id)
        if supplier is None or (merchant and supplier.id == merchant.id):
            raise ApiError("A business can't pay its own invoice", status_code=409)
        tp.trade_invoice_reference, tp.amount, tp.currency = invoice.reference, invoice.total, invoice.currency
        tp.corridor = "ZA-ZA"
        tp.beneficiary_details = {"name": supplier.business_name, "type": "business", "merchant_id": str(supplier.id),
                                  "country": supplier.country_code, "invoice": invoice.reference}
        tp.invoice_ref = invoice.reference
        condition = body.get("releaseCondition") or "buyer_confirmation"
        if condition not in ("buyer_confirmation", "delivery_verified"):
            raise ApiError("releaseCondition must be buyer_confirmation or delivery_verified")
        if settlement == "escrow":
            tp.beneficiary_details["release_condition"] = condition
    else:
        if settlement == "escrow":
            raise ApiError("Escrow is available for payments to BukkaPay businesses; transfers abroad settle instantly")
        if rec.tier < (3 if merchant else 2):
            raise ApiError("Complete Tier 2 verification (live face scan, address and source of funds) to pay abroad"
                           if not merchant else "Complete business verification (Tier 3) to pay abroad", status_code=403)
        from app.models.payouts import Payout, PayoutRecipient

        try:
            payout = await db.get(Payout, uuid.UUID(str(body.get("payoutId") or "")))
        except ValueError:
            payout = None
        if payout is None or payout.user_id != user.id or payout.status != "quoted":
            raise ApiError("Get a quote for the transfer abroad first", status_code=409)
        recipient = await db.get(PayoutRecipient, payout.recipient_id)
        tp.payout_id, tp.amount, tp.currency = payout.id, Decimal(payout.send_amount) / 100, payout.send_currency
        tp.corridor = f"ZA-{payout.country}"
        tp.beneficiary_details = {"name": f"{recipient.first_name} {recipient.last_name}" if recipient else None,
                                  "type": "external", "country": payout.country, "method": payout.method,
                                  "institution": (recipient.bank_name or recipient.operator) if recipient else None,
                                  "account": (recipient.account_number or recipient.msisdn) if recipient else None,
                                  "receive_amount": str(Decimal(payout.receive_amount) / 100),
                                  "receive_currency": payout.receive_currency}
        if body.get("bopCode"):
            tp.bop_code = await _bop(db, body["bopCode"])
    tp.amount_zar = await _zar(db, tp.amount, tp.currency)
    if tp.amount <= 0:
        raise ApiError("Nothing to pay")
    db.add(tp)
    await db.flush()
    await _event(db, tp, "created", str(user.id), amount=str(tp.amount), currency=tp.currency,
                 amount_zar=str(tp.amount_zar))
    for doc_id in body.get("documentIds") or []:
        doc = await documents.own(db, user.id, str(doc_id))
        if doc.kind is None:
            raise ApiError("Say what each document is before attaching it")
        doc.trade_payment_id = tp.id
        if doc.kind in INVOICE_KINDS and doc.reference:
            tp.invoice_ref = doc.reference
    await db.flush()
    return await evaluate(db, tp, actor=str(user.id))


async def _bop(db: AsyncSession, code: str) -> str:
    row = await db.get(BopCode, str(code).strip())
    if row is None or not row.active or not row.verified or row.direction != "outward":
        raise ApiError("Choose a valid BoP category for this payment")
    return row.code


async def _docs(db: AsyncSession, tp: TradePayment) -> set[str]:
    return {d.kind for d in await documents.for_payment(db, tp.id) if d.kind and d.storage_ref
            and d.status != "rejected"}


async def _repeat_beneficiary(db: AsyncSession, tp: TradePayment) -> bool:
    key = tp.beneficiary_details.get("merchant_id") or tp.beneficiary_details.get("account")
    if not key:
        return False
    q = select(TradePayment).where(TradePayment.id != tp.id, TradePayment.status.in_(profile.EXECUTED))
    q = q.where(TradePayment.payer_merchant_id == tp.payer_merchant_id) if tp.payer_merchant_id else \
        q.where(TradePayment.payer_user_id == tp.payer_user_id)
    for prior in (await db.execute(q.limit(500))).scalars():
        if key in (prior.beneficiary_details.get("merchant_id"), prior.beneficiary_details.get("account")):
            return True
    return False


async def _first_time_high_value(db: AsyncSession, tp: TradePayment) -> bool:
    s = get_settings()
    if tp.amount_zar < s.trade_edd_threshold_zar:
        return False
    q = select(TradePayment.id).where(TradePayment.id != tp.id, TradePayment.status.in_(profile.EXECUTED),
                                      TradePayment.amount_zar >= s.trade_edd_threshold_zar)
    q = q.where(TradePayment.payer_merchant_id == tp.payer_merchant_id) if tp.payer_merchant_id else \
        q.where(TradePayment.payer_user_id == tp.payer_user_id)
    return (await db.execute(q.limit(1))).first() is None


async def _record(db: AsyncSession, tp: TradePayment) -> KycKybRecord:
    if tp.payer_merchant_id:
        merchant = await db.get(Merchant, tp.payer_merchant_id)
        if merchant is None:
            raise ApiError("Business not found", status_code=404)
        return await profile.for_merchant(db, merchant, lock=True)
    user = await db.get(User, tp.payer_user_id)
    if user is None:
        raise ApiError("Account not found", status_code=404)
    return await profile.for_user(db, user, lock=True)


async def evaluate(db: AsyncSession, tp: TradePayment, *, actor: str) -> TradePayment:
    if tp.status not in OPEN:
        return tp
    s = get_settings()
    rec = await _record(db, tp)
    reasons: list[str] = []
    business = tp.payer_merchant_id is not None

    # AML: screening hits flag the payment (and the register gets an alert once).
    hit = rec.screening_status in ("potential_match", "match") or rec.risk_rating == "high"
    if rec.screening_status in ("potential_match", "match") and tp.aml_flag_status == "clear":
        tp.aml_flag_status = "flagged"
        from app.compliance import alerts as aml_alerts

        await aml_alerts.create(db, source="screening", rule="trade_payment_screening_hit", user_id=tp.payer_user_id,
                                merchant_id=tp.payer_merchant_id,
                                transactions=[{"kind": "trade_payment", "reference": tp.reference,
                                               "amount": str(tp.amount), "currency": tp.currency,
                                               "occurred_at": tp.created_at.isoformat() if tp.created_at else None,
                                               "method": "wallet", "direction": "out"}])
    if hit:
        reasons.append("Sanctions / PEP screening hit" if rec.screening_status in ("potential_match", "match")
                       else "High-risk customer")

    over_limit = False
    pre_approved = False
    if business:
        limit, monthly = rec.pre_approved_trade_limit_zar, rec.monthly_trade_limit_zar
        mtd = await profile.month_to_date_zar(db, merchant_id=tp.payer_merchant_id)
        if rec.tier == 3 and limit is not None and tp.amount_zar <= limit and \
                (monthly is None or mtd + tp.amount_zar <= monthly):
            pre_approved = True
        elif rec.tier == 3 and limit is not None:
            over_limit = True
            reasons.append(f"Above the pre-approved limit (R{limit:,.2f} per trade"
                           + (f", R{monthly:,.2f} a month; R{mtd:,.2f} used" if monthly is not None else "") + ")")
        elif rec.tier < 3:
            reasons.append("Business not fully verified (Tier 3)")
        else:
            reasons.append("No pre-approved trade limit set for this business")
    else:
        if rec.tier < 1:
            raise ApiError("Verify your identity to make trade payments", status_code=403)
        if rec.tier == 1:
            day = await profile.day_to_date_zar(db, tp.payer_user_id)
            month = await profile.month_to_date_zar(db, user_id=tp.payer_user_id)
            if day + tp.amount_zar > s.tier1_daily_limit_zar or month + tp.amount_zar > s.tier1_monthly_limit_zar:
                over_limit = True
                reasons.append(f"Above the Tier 1 limits (R{s.tier1_daily_limit_zar:,.0f} a day, "
                               f"R{s.tier1_monthly_limit_zar:,.0f} a month): complete Tier 2 to raise them")
        if tp.kind == "cross_border":
            kind, why = profile.allowance_for(rec, tp.amount_zar)
            tp.allowance = kind
            if kind is None:
                over_limit = True
                reasons.append(why or "Above the SARB allowance")

    # Documents.
    first_time = await _first_time_high_value(db, tp)
    if first_time:
        reasons.append(f"First trade payment of R{s.trade_edd_threshold_zar:,.0f} or more")
    if tp.amount_zar >= s.trade_edd_threshold_zar and not pre_approved:
        reasons.append(f"High value (R{tp.amount_zar:,.2f})")
    required = ["invoice"]
    if tp.kind == "cross_border":
        required.append("bop_code")
    if first_time or hit or over_limit:
        required.append("source_of_funds")
    have = await _docs(db, tp)
    # A BukkaPay-issued trade invoice is the invoice: the supplier issued it on BukkaPay, with items, HS codes and origin.
    missing = [r for r in required if (r == "invoice" and not have & set(INVOICE_KINDS) and not tp.trade_invoice_reference)
               or (r == "bop_code" and not tp.bop_code) or (r == "source_of_funds" and "source_of_funds" not in have)]
    tp.required_documents, tp.route_reasons = required, sorted(set(reasons))
    if missing:
        tp.status = "pending_documents"
        await _event(db, tp, "documents_needed", actor, missing=missing)
        return tp

    repeat = await _repeat_beneficiary(db, tp)
    auto = (pre_approved and repeat and not hit) if business else \
        (not hit and not over_limit and tp.amount_zar < s.trade_edd_threshold_zar)
    if business and pre_approved and not repeat:
        tp.route_reasons = sorted(set(tp.route_reasons + ["First payment to this beneficiary"]))
    if auto:
        tp.route = "auto"
        tp.status = "approved"
        await _event(db, tp, "auto_approved", "system", rule="pre_approved_limit" if business else "within_tier")
        await execute(db, tp, actor="system")
    else:
        tp.route = "edd"
        if tp.status != "pending_edd_review":
            tp.status = "pending_edd_review"
            await _event(db, tp, "routed_to_edd", "system", reasons=tp.route_reasons)
    await db.flush()
    return tp


async def execute(db: AsyncSession, tp: TradePayment, *, actor: str) -> TradePayment:
    """Run the existing payment flow for an approved trade payment, atomically (savepoint)."""
    if tp.status != "approved":
        raise ApiError(f"This trade payment is {tp.status}", status_code=409)
    user = await db.get(User, tp.payer_user_id)
    if user is None:
        raise ApiError("Account not found", status_code=404)
    try:
        async with db.begin_nested():
            if tp.kind == "domestic":
                from app.trade import service as trade

                if not tp.trade_invoice_reference:
                    raise ApiError("No trade invoice on this payment")

                if tp.settlement == "escrow":
                    contract = await trade.fund_escrow(
                        db, tp.payer_user_id, tp.trade_invoice_reference, from_card_id=str(tp.from_card_id),
                        idempotency_key=tp.reference,
                        release_condition=tp.beneficiary_details.get("release_condition") or "buyer_confirmation")
                    tp.escrow_contract_id, tp.journal_entry_id = contract.id, contract.funded_entry_id
                    tp.beneficiary_details = {**tp.beneficiary_details, "escrow": contract.reference}
                    tp.status = "held_in_escrow"
                else:
                    _invoice, receipt = await trade.pay_instant(db, tp.payer_user_id, tp.trade_invoice_reference,
                                                                from_card_id=str(tp.from_card_id))
                    tp.journal_entry_id = getattr(receipt, "journal_entry_id", None)
                    tp.status = "completed"
            else:
                from app.payouts import service as payouts

                payout = await payouts.confirm(db, user, str(tp.payout_id))
                tp.journal_entry_id = payout.debit_entry_id
                tp.status = "completed"
                rec = await _record(db, tp)
                if tp.payer_merchant_id is None and tp.allowance:
                    profile.use_allowance(rec, tp.allowance, tp.amount_zar)
                await _start_customs_tracker(db, tp)
            tp.executed_at = datetime.now(UTC)
    except ApiError as e:
        tp.status, tp.failure_reason = "failed", e.message[:500]
        await _event(db, tp, "failed", actor, reason=e.message)
        await db.flush()
        return tp
    await _event(db, tp, "executed", actor, status=tp.status,
                 journal_entry_id=str(tp.journal_entry_id) if tp.journal_entry_id else None)
    return tp


async def _start_customs_tracker(db: AsyncSession, tp: TradePayment) -> None:
    code = await db.get(BopCode, tp.bop_code) if tp.bop_code else None
    if code is None or not code.advance_import:
        tp.customs_status = "not_required"
        return
    due = datetime.now(UTC) + timedelta(days=get_settings().customs_docs_due_days)
    for kind, note in (("bill_of_lading", "Bill of lading or airway bill for the goods"),
                       ("sars_sad500", "SARS SAD 500 customs declaration")):
        db.add(TradeDocument(user_id=tp.payer_user_id, merchant_id=tp.payer_merchant_id, trade_payment_id=tp.id,
                             kind=kind, status="awaiting", due_at=due, notes=note))
    tp.customs_status, tp.customs_due_at = "awaiting", due
    await db.flush()
    await _event(db, tp, "customs_tracker_started", "system", due_at=due.isoformat())


async def review(db: AsyncSession, tp_id: str, *, decision: str, note: str, by: str) -> TradePayment:
    tp = await get(db, tp_id, lock=True)
    if tp.status != "pending_edd_review":
        raise ApiError(f"This payment is {tp.status}, not waiting for review", status_code=409)
    if decision not in ("approve", "reject"):
        raise ApiError("Approve or reject")
    if len(note.strip()) < 10:
        raise ApiError("Record the reasons for the decision (kept permanently)")
    tp.reviewed_by, tp.reviewed_at, tp.review_note = by[:80], datetime.now(UTC), note.strip()[:4000]
    docs = [{"id": str(d.id), "kind": d.kind, "sha256": d.sha256} for d in await documents.for_payment(db, tp.id)]
    await _event(db, tp, f"edd_{decision}d", by, note=tp.review_note, documents=docs)
    if decision == "reject":
        tp.status = "rejected"
        await db.flush()
        return tp
    tp.status = "approved"
    await db.flush()
    return await execute(db, tp, actor=by)


async def cancel(db: AsyncSession, user: User, tp_id: str) -> TradePayment:
    tp = await get(db, tp_id, lock=True)
    if tp.payer_user_id != user.id:
        raise ApiError("Trade payment not found", status_code=404)
    if tp.status not in OPEN:
        raise ApiError(f"This payment is {tp.status}", status_code=409)
    tp.status = "cancelled"
    await _event(db, tp, "cancelled", str(user.id))
    return tp


async def get(db: AsyncSession, tp_id: str, *, lock: bool = False) -> TradePayment:
    try:
        tp = await db.get(TradePayment, uuid.UUID(tp_id), with_for_update=lock)
    except ValueError:
        tp = None
    if tp is None:
        raise ApiError("Trade payment not found", status_code=404)
    await sync_escrow(db, tp)
    return tp


async def sync_escrow(db: AsyncSession, tp: TradePayment) -> None:
    if tp.status != "held_in_escrow" or not tp.escrow_contract_id:
        return
    from app.models.trade import EscrowContract

    c = await db.get(EscrowContract, tp.escrow_contract_id)
    if c is not None and c.status == "released":
        tp.status = "released_on_milestone"
        await _event(db, tp, "escrow_released", "system", contract=c.reference)
    elif c is not None and c.status == "refunded":
        tp.status = "cancelled"
        await _event(db, tp, "escrow_refunded", "system", contract=c.reference)


async def as_dict(db: AsyncSession, tp: TradePayment, *, events: bool = False) -> dict:
    iso = lambda v: v.isoformat() if v else None  # noqa: E731
    out = {"id": str(tp.id), "reference": tp.reference, "kind": tp.kind, "settlement": tp.settlement,
           "status": tp.status, "amount": str(tp.amount), "currency": tp.currency, "amountZar": str(tp.amount_zar),
           "corridor": tp.corridor, "bopCode": tp.bop_code, "invoiceRef": tp.invoice_ref, "purpose": tp.purpose,
           "originator": tp.originator_details, "beneficiary": tp.beneficiary_details, "route": tp.route,
           "routeReasons": tp.route_reasons, "requiredDocuments": tp.required_documents,
           "amlFlagStatus": tp.aml_flag_status, "allowance": tp.allowance, "reviewedBy": tp.reviewed_by,
           "reviewedAt": iso(tp.reviewed_at), "reviewNote": tp.review_note, "customsStatus": tp.customs_status,
           "customsDueAt": iso(tp.customs_due_at), "failureReason": tp.failure_reason, "executedAt": iso(tp.executed_at),
           "createdAt": iso(tp.created_at),
           "escrowStatus": {"held_in_escrow": "HELD_IN_ESCROW", "released_on_milestone": "RELEASED_ON_MILESTONE"}
           .get(tp.status), "documents": [documents.as_dict(d) for d in await documents.for_payment(db, tp.id)],
           "tradeInvoiceReference": tp.trade_invoice_reference,
           "escrowReference": (tp.beneficiary_details or {}).get("escrow"), "receipt": None}
    if tp.journal_entry_id:  # the receipt BukkaPay issued for this payment (instant payment or escrow funding)
        from app.models.trade import TradeReceipt

        out["receipt"] = (await db.execute(select(TradeReceipt.receipt_number).where(
            TradeReceipt.journal_entry_id == tp.journal_entry_id).limit(1))).scalar_one_or_none()
    if events:
        out["events"] = [{"event": e.event, "actor": e.actor, "details": e.details, "at": iso(e.created_at)}
                         for e in (await db.execute(select(TradePaymentEvent).where(
                             TradePaymentEvent.trade_payment_id == tp.id).order_by(TradePaymentEvent.created_at)))
                         .scalars()]
    return out


async def listing(db: AsyncSession, *, user_id=None, status: str | None = None, kind: str | None = None,
                  corridor: str | None = None, bop_code: str | None = None, start=None, end=None,
                  limit: int = 200) -> list[dict]:
    q = select(TradePayment)
    if user_id:
        q = q.where(TradePayment.payer_user_id == user_id)
    if status:
        q = q.where(TradePayment.status == status)
    if kind:
        q = q.where(TradePayment.kind == kind)
    if corridor:
        q = q.where(TradePayment.corridor == corridor)
    if bop_code:
        q = q.where(TradePayment.bop_code == bop_code)
    if start:
        q = q.where(TradePayment.created_at >= start)
    if end:
        q = q.where(TradePayment.created_at < end)
    rows = (await db.execute(q.order_by(TradePayment.created_at.desc()).limit(limit))).scalars().all()
    out = []
    for tp in rows:
        await sync_escrow(db, tp)
        out.append(await as_dict(db, tp))
    return out
