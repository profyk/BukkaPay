"""Bulk payouts for businesses (payroll, suppliers, agents): upload a CSV, see every row validated, submit, have
it approved, and every valid row is paid as an ordinary merchant global payout (app.payouts.merchant) — same
beneficiary rules, FX pricing, fees, rail check, sanctions screening, limits, BukkaPay review threshold, ledger
hold and rail confirmation. Nothing here moves money by itself.

Lifecycle:  draft ──submit──▶ (owner: processing | staff: pending_approval ──owner approve──▶ processing)
            processing ──every row created or failed──▶ completed            draft/pending ──▶ cancelled/rejected
Rows:       valid | invalid (reason)  →  created (its payout) | failed (reason; no money moved for it) | skipped

Safety:
- Each row is created in its own savepoint: one bad row never rolls back the others; a row is created once
  (item.payout_id), so re-running the job (worker retry) can't pay anyone twice.
- Up to INLINE_MAX rows run inside the approval request; bigger batches run in the worker in chunks.
- The whole batch must fit the business balance (rows + estimated fees) before it starts.
- Duplicate rows (same account and amount) inside one upload are refused unless removed.
"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.models.merchant import Merchant
from app.models.payouts import Payout, PayoutBatch, PayoutBatchItem, PayoutRecipient
from app.network import fees, limits, outbox
from app.payouts import merchant as mp

MAX_ROWS = 500
MAX_CSV_BYTES = 512 * 1024
INLINE_MAX = 25
CHUNK = 50
COLUMNS = ["first_name", "last_name", "country", "method", "account_number", "bank_code", "bank_name",
           "branch_code", "msisdn", "operator", "amount", "purpose", "reference"]
TEMPLATE = ",".join(COLUMNS) + "\n" + (
    "Thandi,Mokoena,ZA,bank,62012345678,fnb,FNB,250655,,,1500.00,salary,March salary\n"
    "Tendai,Moyo,ZW,mobile_wallet,,,,,+263771234567,ecocash,50.00,supplier_payment,Invoice 113\n")
ALIASES = {"firstname": "first_name", "name": "first_name", "lastname": "last_name", "surname": "last_name",
           "accountnumber": "account_number", "account": "account_number", "bankcode": "bank_code",
           "bankname": "bank_name", "bank": "bank_name", "branchcode": "branch_code", "branch": "branch_code",
           "phone": "msisdn", "mobile": "msisdn", "mobilenumber": "msisdn", "network": "operator",
           "countrycode": "country"}


def _key(h: str) -> str:
    k = (h or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    return ALIASES.get(k, next((c for c in COLUMNS if c.replace("_", "") == k), k))


def parse_csv(text: str) -> list[dict]:
    if len(text.encode("utf-8")) > MAX_CSV_BYTES:
        raise ApiError("The file is too large (512 KB at most). Split it into several batches.")
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ApiError("The file has no payment rows. Use the template's columns, one payment per line.")
    header = [_key(h) for h in rows[0]]
    for needed in ("first_name", "last_name", "country", "method", "amount"):
        if needed not in header:
            raise ApiError(f"Missing column: {needed}. Download the template to see the columns.")
    return [{header[i]: (cell or "").strip() for i, cell in enumerate(r) if i < len(header)} for r in rows[1:]]


def _amount(raw: str, ccy: str) -> int:
    try:
        d = Decimal((raw or "").replace(",", "").replace(" ", ""))
    except InvalidOperation:
        raise ApiError("Amount isn't a number") from None
    if d <= 0:
        raise ApiError("Amount must be more than 0")
    if d != d.quantize(Decimal("0.01")):
        raise ApiError("Amount has more than 2 decimals")
    return mp.engine._minor(d, ccy)


def _account_key(d: dict) -> str:
    return "|".join([d.get("country", ""), d.get("method", ""), d.get("account_number") or d.get("msisdn") or ""])


async def create(db: AsyncSession, merchant: Merchant, user_id, *, name: str, source_currency: str,
                 rows: list[dict]) -> PayoutBatch:
    from app.payouts.validation import required_extra, validate_recipient

    await mp._gate(db, merchant)
    ccy = (source_currency or "").upper()
    if not (name or "").strip():
        raise ApiError("Give the batch a name (e.g. March salaries)")
    if not rows:
        raise ApiError("Add at least one payment")
    if len(rows) > MAX_ROWS:
        raise ApiError(f"A batch can have at most {MAX_ROWS} payments. Split it into several batches.")
    if ccy not in [b["currency"] for b in await mp.balances(db, merchant)]:
        raise ApiError(f"Your business has no {ccy} balance to pay from")
    batch = PayoutBatch(merchant_id=merchant.id, created_by=user_id, name=name.strip()[:80], source_currency=ccy,
                        status="draft", item_count=len(rows))
    db.add(batch)
    await db.flush()
    seen: dict[str, int] = {}
    for n, raw in enumerate(rows, start=1):
        item = PayoutBatchItem(batch_id=batch.id, line_no=n, status="valid")
        try:
            country = (raw.get("country") or "").upper()
            method = {"mobile": "mobile_wallet", "momo": "mobile_wallet", "wallet": "mobile_wallet"}.get(
                (raw.get("method") or "").lower(), (raw.get("method") or "").lower())
            from app.payouts.validation import rules

            currency = rules(country or "?").currency
            clean = validate_recipient(
                country=country, method=method, currency=currency, first_name=raw.get("first_name") or "",
                last_name=raw.get("last_name") or "", account_number=raw.get("account_number") or None,
                branch_code=raw.get("branch_code") or None, bank_code=raw.get("bank_code") or None,
                msisdn=raw.get("msisdn") or None, operator=(raw.get("operator") or "").lower() or None)
            purpose = (raw.get("purpose") or "").strip()[:40] or None
            if "purpose" in required_extra(country, method) and not purpose:
                raise ApiError("Payouts there need a purpose (e.g. salary, supplier_payment)")
            item.amount = _amount(raw.get("amount") or "", ccy)
            item.data = {**clean, "bank_name": (raw.get("bank_name") or "")[:80] or None, "purpose": purpose,
                         "reference": (raw.get("reference") or "")[:60] or None}
            key = _account_key(clean) + f"|{item.amount}"
            if key in seen:
                raise ApiError(f"Same recipient and amount as line {seen[key]}: remove the duplicate")
            seen[key] = n
        except ApiError as e:
            item.status, item.error = "invalid", e.message
            item.data = {k: v for k, v in raw.items() if k in COLUMNS and k not in ("account_number", "msisdn")}
            acct = raw.get("account_number") or raw.get("msisdn") or ""
            if acct:
                item.data["account"] = f"•••{acct[-4:]}"
        db.add(item)
    await db.flush()
    await _recount(db, batch)
    return batch


async def _recount(db: AsyncSession, batch: PayoutBatch) -> None:
    valid, total = (await db.execute(select(func.count(PayoutBatchItem.id), func.coalesce(func.sum(PayoutBatchItem.amount), 0))
                                     .where(PayoutBatchItem.batch_id == batch.id,
                                            PayoutBatchItem.status.in_(("valid", "created"))))).one()
    batch.valid_count, batch.total_send = int(valid), int(total)
    await db.flush()


async def own(db: AsyncSession, merchant: Merchant, batch_id, *, lock: bool = False) -> PayoutBatch:
    try:
        bid = uuid.UUID(str(batch_id))
    except ValueError:
        raise ApiError("Batch not found", status_code=404) from None
    stmt = select(PayoutBatch).where(PayoutBatch.id == bid, PayoutBatch.merchant_id == merchant.id)
    b = (await db.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
    if b is None:
        raise ApiError("Batch not found", status_code=404)
    return b


async def _estimate_fees(db: AsyncSession, merchant: Merchant, batch: PayoutBatch) -> int:
    total = 0
    for it in (await db.execute(select(PayoutBatchItem).where(PayoutBatchItem.batch_id == batch.id,
                                                              PayoutBatchItem.status == "valid"))).scalars():
        f = await fees.compute(db, "payout", mp._dec(it.amount, batch.source_currency), currency=batch.source_currency,
                               country=merchant.country_code, method=it.data.get("method"), customer_type="business")
        total += mp.engine._minor(f.fee, batch.source_currency)
    return total


async def _require_funds(db: AsyncSession, merchant: Merchant, batch: PayoutBatch) -> None:
    account = await ledger_accounts.merchant_account(db, merchant, batch.source_currency)
    need = mp._dec(batch.total_send + batch.total_fee, batch.source_currency)
    if Decimal(account.balance or 0) < need:
        raise ApiError(f"Not enough {batch.source_currency} for this batch: {need} needed including fees, "
                       f"{Decimal(account.balance or 0):.2f} available", status_code=409)


async def submit(db: AsyncSession, merchant: Merchant, user_id, role: str, batch_id, *, skip_invalid: bool) -> PayoutBatch:
    """PIN checked by the route. The owner's batch starts at once; a staff member's waits for the owner."""
    await mp._gate(db, merchant)
    batch = await own(db, merchant, batch_id, lock=True)
    if batch.status in ("cancelled", "rejected"):
        raise ApiError(f"This batch was {batch.status}: upload it again to pay it", status_code=409)
    if batch.status != "draft":
        return batch  # a replayed tap
    invalid = (await db.execute(select(func.count(PayoutBatchItem.id)).where(
        PayoutBatchItem.batch_id == batch.id, PayoutBatchItem.status == "invalid"))).scalar_one()
    if invalid and not skip_invalid:
        raise ApiError(f"{invalid} row(s) have errors. Fix and upload again, or submit without them.", status_code=409)
    await _recount(db, batch)
    if batch.valid_count == 0:
        raise ApiError("There are no valid payments in this batch")
    batch.total_fee = await _estimate_fees(db, merchant, batch)
    await _require_funds(db, merchant, batch)
    batch.submitted_at = datetime.now(UTC)
    if role in mp.APPROVERS:
        batch.approved_by, batch.approved_at = user_id, datetime.now(UTC)
        return await _start(db, merchant, batch)
    batch.status = "pending_approval"
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, merchant.user_id, NotificationType.INFO, "Bulk payout waiting for your approval",
        f"{batch.name}: {batch.valid_count} payments, {batch.source_currency} "
        f"{mp._dec(batch.total_send, batch.source_currency)}.", related_id=str(batch.id), related_type="payout_batch")
    await db.flush()
    return batch


async def approve(db: AsyncSession, merchant: Merchant, approver_id, batch_id) -> PayoutBatch:
    await mp._gate(db, merchant)
    batch = await own(db, merchant, batch_id, lock=True)
    if batch.status != "pending_approval":
        raise ApiError("Only batches waiting for approval can be approved")
    if batch.created_by == approver_id:
        raise ApiError("Someone other than the person who uploaded it must approve", status_code=403)
    batch.total_fee = await _estimate_fees(db, merchant, batch)
    await _require_funds(db, merchant, batch)
    batch.approved_by, batch.approved_at = approver_id, datetime.now(UTC)
    return await _start(db, merchant, batch)


async def reject(db: AsyncSession, merchant: Merchant, user_id, batch_id, reason: str) -> PayoutBatch:
    batch = await own(db, merchant, batch_id, lock=True)
    if batch.status != "pending_approval":
        raise ApiError("Only batches waiting for approval can be rejected")
    batch.status, batch.rejection_reason = "rejected", (reason or "Rejected by the owner")[:500]
    await _close_rows(db, batch)
    return batch


async def cancel(db: AsyncSession, merchant: Merchant, user_id, role: str, batch_id) -> PayoutBatch:
    batch = await own(db, merchant, batch_id, lock=True)
    if batch.status not in ("draft", "pending_approval"):
        raise ApiError("A batch can only be cancelled before it starts paying")
    if batch.created_by != user_id and role not in mp.APPROVERS:
        raise ApiError("Only the person who uploaded it or the owner can cancel it", status_code=403)
    batch.status = "cancelled"
    await _close_rows(db, batch)
    return batch


async def _close_rows(db: AsyncSession, batch: PayoutBatch) -> None:
    for it in (await db.execute(select(PayoutBatchItem).where(PayoutBatchItem.batch_id == batch.id,
                                                              PayoutBatchItem.status == "valid"))).scalars():
        it.status = "skipped"
    await db.flush()


async def _start(db: AsyncSession, merchant: Merchant, batch: PayoutBatch) -> PayoutBatch:
    batch.status = "processing"
    await db.flush()
    if batch.valid_count <= INLINE_MAX:
        await execute(db, batch.id, limit=INLINE_MAX)
    else:
        await outbox.enqueue(db, "payout_batch.execute", {"batch_id": str(batch.id)})
    return batch


async def _recipient(db: AsyncSession, merchant: Merchant, user_id, d: dict) -> PayoutRecipient:
    """Reuse the business's existing beneficiary for the same account; else save a new one."""
    acct = d.get("account_number")
    msisdn = d.get("msisdn")
    stmt = select(PayoutRecipient).where(
        PayoutRecipient.merchant_id == merchant.id, PayoutRecipient.deleted_at.is_(None),
        PayoutRecipient.country == d["country"], PayoutRecipient.method == d["method"],
        PayoutRecipient.first_name == d["first_name"], PayoutRecipient.last_name == d["last_name"])
    stmt = stmt.where(PayoutRecipient.account_number == acct) if acct else stmt.where(PayoutRecipient.msisdn == msisdn)
    found = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    if found is not None:
        return found
    fields = {k: d.get(k) for k in ("country", "currency", "method", "first_name", "last_name", "account_number",
                                    "branch_code", "bank_code", "msisdn", "operator") if d.get(k) is not None}
    r = PayoutRecipient(user_id=user_id, merchant_id=merchant.id, bank_name=d.get("bank_name"), extra={}, **fields)
    db.add(r)
    await db.flush()
    return r


async def execute(db: AsyncSession, batch_id, *, limit: int = CHUNK) -> PayoutBatch | None:
    """Create the payouts for up to `limit` rows not done yet. Idempotent: a row is created once."""
    batch = (await db.execute(select(PayoutBatch).where(PayoutBatch.id == uuid.UUID(str(batch_id)))
                              .with_for_update())).scalar_one_or_none()
    if batch is None or batch.status != "processing":
        return batch
    merchant = await db.get(Merchant, batch.merchant_id)
    if merchant is None:  # the business row can't vanish (FK RESTRICT); stop rather than guess
        return batch
    owner = await mp._gate(db, merchant)
    todo = (await db.execute(select(PayoutBatchItem).where(PayoutBatchItem.batch_id == batch.id,
                                                           PayoutBatchItem.status == "valid")
                             .order_by(PayoutBatchItem.line_no).limit(limit))).scalars().all()
    for item in todo:
        try:
            async with db.begin_nested():
                recipient = await _recipient(db, merchant, batch.created_by, item.data)
                payout = await mp.quote(db, merchant, batch.created_by, recipient_id=recipient.id,
                                        source_currency=batch.source_currency, amount=item.amount, side="send",
                                        purpose=item.data.get("purpose"))
                await limits.check(db, owner, "merchant_payout",
                                   mp._dec(payout.send_amount + payout.fee_amount, payout.send_currency),
                                   currency=payout.send_currency, country=merchant.country_code)
                payout.approved_by, payout.approved_at = batch.approved_by, batch.approved_at
                await mp._confirm(db, merchant, owner, payout, actor=batch.approved_by)
                item.recipient_id, item.payout_id, item.status, item.error = recipient.id, payout.id, "created", None
        except ApiError as e:
            item.status, item.error = "failed", e.message[:500]
        await db.flush()
    left = (await db.execute(select(func.count(PayoutBatchItem.id)).where(
        PayoutBatchItem.batch_id == batch.id, PayoutBatchItem.status == "valid"))).scalar_one()
    if left:
        await outbox.enqueue(db, "payout_batch.execute", {"batch_id": str(batch.id)})
    else:
        batch.status, batch.completed_at = "completed", datetime.now(UTC)
        counts = await _counts(db, batch)
        from app.merchants import webhooks_out

        await webhooks_out.emit(db, merchant.id, "payout_batch.processed", {
            "batchId": str(batch.id), "name": batch.name, "created": counts["created"], "failed": counts["failed"]})
    await db.flush()
    return batch


async def _counts(db: AsyncSession, batch: PayoutBatch) -> dict:
    rows = (await db.execute(select(PayoutBatchItem.status, func.count()).where(PayoutBatchItem.batch_id == batch.id)
                             .group_by(PayoutBatchItem.status))).all()
    out = {s: 0 for s in ("valid", "invalid", "created", "failed", "skipped")}
    out.update({s: int(n) for s, n in rows})
    return out


def _money(minor: int, ccy: str) -> str:
    return f"{mp._dec(minor, ccy):.2f}"


async def present(db: AsyncSession, batch: PayoutBatch, *, items: bool = False) -> dict:
    out: dict = {"id": str(batch.id), "name": batch.name, "status": batch.status, "sourceCurrency": batch.source_currency,
           "itemCount": batch.item_count, "validCount": batch.valid_count,
           "totalSend": _money(batch.total_send, batch.source_currency),
           "totalFee": _money(batch.total_fee, batch.source_currency),
           "createdBy": str(batch.created_by), "approvedBy": str(batch.approved_by) if batch.approved_by else None,
           "rejectionReason": batch.rejection_reason, "counts": await _counts(db, batch),
           "createdAt": batch.created_at.isoformat() if batch.created_at else None,
           "completedAt": batch.completed_at.isoformat() if batch.completed_at else None}
    if items:
        rows = (await db.execute(select(PayoutBatchItem).where(PayoutBatchItem.batch_id == batch.id)
                                 .order_by(PayoutBatchItem.line_no))).scalars().all()
        payouts = {p.id: p for p in (await db.execute(select(Payout).where(
            Payout.id.in_([r.payout_id for r in rows if r.payout_id])))).scalars()} if rows else {}
        items_out: list[dict] = []
        out["items"] = items_out
        for r in rows:
            d = r.data or {}
            acct = d.get("account_number") or d.get("msisdn")
            p = payouts.get(r.payout_id) if r.payout_id else None
            items_out.append({
                "line": r.line_no, "status": r.status, "error": r.error,
                "name": f"{d.get('first_name', '')} {d.get('last_name', '')}".strip(),
                "country": d.get("country"), "method": d.get("method"),
                "account": f"•••{acct[-4:]}" if acct else d.get("account"),
                "amount": _money(r.amount, batch.source_currency) if r.amount else d.get("amount"),
                "reference": d.get("reference"),
                "payout": {"id": str(p.id), "reference": p.reference, "status": p.status,
                           "statusLabel": mp.STATUS_LABEL.get(p.status, p.status)} if p else None})
    return out


async def results_csv(db: AsyncSession, batch: PayoutBatch) -> str:
    data = await present(db, batch, items=True)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["line", "name", "country", "account", "amount", "currency", "row_status", "payout_reference",
                "payout_status", "error", "your_reference"])
    for it in data["items"]:
        p = it["payout"] or {}
        w.writerow([it["line"], it["name"], it["country"], it["account"], it["amount"], batch.source_currency,
                    it["status"], p.get("reference", ""), p.get("statusLabel", ""), it["error"] or "",
                    it["reference"] or ""])
    return buf.getvalue()
