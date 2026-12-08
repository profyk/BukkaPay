"""Sponsor-bank rail operations (Admin → Treasury → Bank payments).

    create_file      bank payouts waiting in one currency → one pain.001 file (debtor = BukkaPay's payouts account)
    import_pain002   the bank's status report → paid / processing / failed per payout
    import_camt053   the bank's statement → booked payouts confirmed paid, returns reversed, closing balance
                     recorded as the custodian's statement balance (proof of reserve)

Every import is stored once (sha256) and applied through app.payouts.service.apply_event, so a file can't move a
payout twice and the state machine refuses late or out-of-order statuses (they are flagged for operations).
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, date, datetime, time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.banking import iso20022 as iso
from app.core.errors import ApiError
from app.governance import audit
from app.models.bank_rail import BankAccount, BankFileImport, BankPaymentFile
from app.models.ledger import CustodianBalanceSnapshot
from app.models.payouts import Payout, PayoutRecipient
from app.payouts import rails as rails_mod
from app.payouts import service as payouts

RAIL = "bank"
MAX_PER_FILE = 500


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def payouts_account(db: AsyncSession, currency: str, account_id: str | None = None) -> BankAccount:
    q = select(BankAccount).where(BankAccount.purpose == "payouts", BankAccount.status == "active",
                                  BankAccount.currency == currency.upper())
    if account_id:
        q = q.where(BankAccount.id == account_id)
    account = (await db.execute(q.order_by(BankAccount.created_at))).scalars().first()
    if account is None:
        raise ApiError(f"No active payouts bank account in {currency.upper()} (Treasury → Bank accounts)", status_code=409)
    return account


async def waiting(db: AsyncSession) -> dict[str, int]:
    """Bank payouts accepted by the rail and not yet in a file, per receive currency."""
    rows = (await db.execute(select(Payout.receive_currency).where(
        Payout.rail == RAIL, Payout.status == "submitted", Payout.bank_file_id.is_(None)))).scalars().all()
    out: dict[str, int] = {}
    for c in rows:
        out[c] = out.get(c, 0) + 1
    return out


async def create_file(db: AsyncSession, *, currency: str, by: str, account_id: str | None = None,
                      execution_date: date | None = None) -> BankPaymentFile:
    currency = currency.upper()
    account = await payouts_account(db, currency, account_id)
    rows = (await db.execute(
        select(Payout).where(Payout.rail == RAIL, Payout.status == "submitted", Payout.bank_file_id.is_(None),
                             Payout.receive_currency == currency)
        .order_by(Payout.confirmed_at).limit(MAX_PER_FILE).with_for_update(skip_locked=True))).scalars().all()
    if not rows:
        raise ApiError(f"No bank payouts in {currency} are waiting for a file", status_code=409)
    transfers = []
    for p in rows:
        r = await db.get(PayoutRecipient, p.recipient_id)
        if r is None:
            raise ApiError(f"Payout {p.reference} has no recipient on file", status_code=409)
        bank_code = (r.bank_code or "").strip().upper() or None
        bic = bank_code if bank_code and iso.BIC_RE.match(bank_code) else None
        transfers.append(iso.CreditTransfer(
            end_to_end_id=p.reference, amount=payouts._dec(p.receive_amount, currency), currency=currency,
            creditor=iso.Party(name=f"{r.first_name} {r.last_name}".strip(), account=r.account_number or "",
                               bic=bic, clearing_code=r.branch_code or (None if bic else bank_code)),
            remittance=f"BukkaPay {p.reference}"))
    now = datetime.now(UTC)
    message_id = f"BKP{now:%Y%m%d}{secrets.token_hex(6).upper()}"
    try:
        xml = iso.build_pain001(
            message_id=message_id, created_at=now, initiator="BukkaPay", currency=currency,
            execution_date=execution_date or now.date(),
            debtor=iso.Party(name=account.account_name, account=account.account_number, bic=account.bank_bic,
                             clearing_code=account.branch_code),
            transfers=transfers)
    except iso.Iso20022Error as e:
        raise ApiError(str(e), status_code=422) from None
    f = BankPaymentFile(bank_account_id=account.id, message_id=message_id, currency=currency, payout_count=len(rows),
                        control_sum=sum((t.amount for t in transfers)), status="created", xml=xml.decode("utf-8"),
                        sha256=_sha(xml), created_by=by)
    db.add(f)
    await db.flush()
    for p in rows:
        p.bank_file_id = f.id
    await audit.record(db, actor_type="admin", actor_id=None, actor_email=by, action="bank_file.create",
                       target_type="bank_payment_file", target_id=str(f.id),
                       details={"message_id": message_id, "currency": currency, "payouts": len(rows),
                                "control_sum": f"{f.control_sum:.2f}", "account": str(account.id)})
    await db.flush()
    return f


async def _record(db: AsyncSession, *, kind: str, data: bytes, by: str) -> BankFileImport:
    digest = _sha(data)
    if (await db.execute(select(BankFileImport.id).where(BankFileImport.sha256 == digest))).first():
        raise ApiError("This file has already been imported", status_code=409)
    rec = BankFileImport(kind=kind, sha256=digest, imported_by=by, summary={})
    db.add(rec)
    await db.flush()
    return rec


async def _apply(db: AsyncSession, event_id: str, reference: str, status: str, reason: str | None) -> str:
    return await payouts.apply_event(db, RAIL, rails_mod.StatusEvent(event_id=event_id, provider_reference=reference,
                                                                     status=status, reason=reason))


async def import_pain002(db: AsyncSession, data: bytes, *, by: str) -> BankFileImport:
    try:
        report = iso.parse_pain002(data)
    except iso.Iso20022Error as e:
        raise ApiError(str(e), status_code=422) from None
    rec = await _record(db, kind="pain002", data=data, by=by)
    rec.message_id = (report.message_id or "")[:35] or None
    f = (await db.execute(select(BankPaymentFile).where(BankPaymentFile.message_id == report.original_message_id))
         ).scalar_one_or_none() if report.original_message_id else None
    statuses = list(report.payments)
    if not statuses and f is not None and (report.group_status or "").upper() == "RJCT":
        # The whole file was refused: every payout in it failed, nothing was paid.
        refs = (await db.execute(select(Payout.reference).where(Payout.bank_file_id == f.id))).scalars().all()
        statuses = [iso.PaymentStatus(ref, "failed", "RJCT", "The bank rejected the payment file") for ref in refs]
    counts: dict[str, int] = {}
    unknown = []
    for s in statuses:
        outcome = await _apply(db, f"pain002:{report.message_id}:{s.end_to_end_id}", s.end_to_end_id, s.status,
                               s.reason)
        counts[outcome] = counts.get(outcome, 0) + 1
        if outcome == "ignored":
            unknown.append(s.end_to_end_id)
    if f is not None:
        codes = {s.status for s in statuses}
        f.status = ("rejected" if codes == {"failed"} else "partially_accepted" if "failed" in codes
                    else "completed" if codes == {"paid"} else "accepted")
        f.status_reported_at = datetime.now(UTC)
    rec.bank_account_id = f.bank_account_id if f is not None else None
    rec.summary = {"originalMessageId": report.original_message_id, "groupStatus": report.group_status,
                   "payments": len(statuses), "outcomes": counts, "unknownReferences": unknown[:50],
                   "file": str(f.id) if f is not None else None}
    await audit.record(db, actor_type="admin", actor_id=None, actor_email=by, action="bank_file.import_pain002",
                       target_type="bank_file_import", target_id=str(rec.id), details=rec.summary)
    await db.flush()
    return rec


async def import_camt053(db: AsyncSession, data: bytes, *, by: str) -> BankFileImport:
    try:
        statements = iso.parse_camt053(data)
    except iso.Iso20022Error as e:
        raise ApiError(str(e), status_code=422) from None
    rec = await _record(db, kind="camt053", data=data, by=by)
    rec.message_id = (statements[0].message_id or "")[:35] or None
    summary: dict = {"statements": []}
    for st in statements:
        account = (await db.execute(select(BankAccount).where(
            BankAccount.account_number == (st.account or ""), BankAccount.currency == (st.currency or "")))
        ).scalar_one_or_none()
        part: dict = {"account": st.account, "currency": st.currency, "matchedAccount": bool(account),
                      "outcomes": {}, "unmatched": 0}
        if account is not None:
            rec.bank_account_id = account.id
            if st.closing_balance is not None and st.closing_balance >= 0 and st.closing_date:
                db.add(CustodianBalanceSnapshot(
                    custodian_id=account.custodian_id, currency=account.currency, balance=st.closing_balance,
                    as_of=datetime.combine(st.closing_date, time(23, 59, 59), tzinfo=UTC), source="statement",
                    reference=f"camt.053 {st.message_id or ''}".strip(), recorded_by=by))
                part["closingBalance"] = f"{st.closing_balance:.2f}"
                rec.statement_date = datetime.combine(st.closing_date, time(0), tzinfo=UTC)
        for entry in st.entries:
            if not entry.booked or not entry.end_to_end_id:
                part["unmatched"] += 1
                continue
            if entry.direction == "debit" and not entry.is_return:
                status, reason = "paid", None
            elif entry.direction == "credit" and entry.is_return:
                status, reason = "returned", f"Returned by the recipient's bank ({entry.reason or 'no reason given'})"
            else:
                part["unmatched"] += 1  # collections and other movements: not payouts
                continue
            outcome = await _apply(db, f"camt053:{st.message_id}:{entry.end_to_end_id}:{status}", entry.end_to_end_id, status,
                                   reason)
            part["outcomes"][outcome] = part["outcomes"].get(outcome, 0) + 1
        summary["statements"].append(part)
    rec.summary = summary
    await audit.record(db, actor_type="admin", actor_id=None, actor_email=by, action="bank_file.import_camt053",
                       target_type="bank_file_import", target_id=str(rec.id), details=summary)
    await db.flush()
    return rec
