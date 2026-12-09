"""BukkaPay's own invoices to merchants: what BukkaPay charged the business.

Two kinds, both built from records that already exist (nothing here moves money):

    plan      one per plan charge (start / upgrade / renewal) — merchant_plan_charges, status "charged"
    fees      one per closed calendar month and currency: the transaction fees BukkaPay kept on the business's
              payments that month (the revenue legs of its payment journal entries)

Each has a stable number, a branded PDF, and is emailed to the business owner once (merchant_statement_sends).
Plan invoices go out when the charge is made; fee statements by the monthly job on the 1st.
"""
from __future__ import annotations

import base64
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ledger import JournalEntry, JournalLine, LedgerAccount
from app.models.merchant import Merchant

PAYMENT_KINDS = ("merchant_payment", "payment_link_payment", "pos_payment", "trade_instant", "marketplace_sale")


@dataclass
class Line:
    description: str
    quantity: int
    amount: Decimal


@dataclass
class Invoice:
    number: str
    kind: str                       # plan | fees
    issued_at: datetime
    period: str | None              # "2026-11" for fee statements
    currency: str
    lines: list[Line] = field(default_factory=list)
    status: str = "paid"
    note: str = ""

    @property
    def total(self) -> Decimal:
        return sum((ln.amount for ln in self.lines), Decimal("0.00"))

    def as_dict(self) -> dict:
        return {"number": self.number, "kind": self.kind, "issuedAt": self.issued_at.isoformat(), "period": self.period,
                "currency": self.currency, "total": f"{self.total:.2f}", "status": self.status, "note": self.note,
                "lines": [{"description": ln.description, "quantity": ln.quantity, "amount": f"{ln.amount:.2f}"}
                          for ln in self.lines]}


def _short(mid) -> str:
    return str(mid).replace("-", "")[:6].upper()


async def plan_invoices(db: AsyncSession, merchant: Merchant) -> list[Invoice]:
    from app.models.plans import MerchantPlan, MerchantPlanCharge

    rows = (await db.execute(select(MerchantPlanCharge).where(
        MerchantPlanCharge.merchant_id == merchant.id, MerchantPlanCharge.status == "charged",
        MerchantPlanCharge.amount > 0).order_by(MerchantPlanCharge.created_at.desc()))).scalars().all()
    names = dict((await db.execute(select(MerchantPlan.code, MerchantPlan.name))).all())
    out = []
    for ch in rows:
        what = {"start": "subscription", "upgrade": "upgrade", "renewal": "renewal"}.get(ch.kind, ch.kind)
        inv = Invoice(number=f"BKP-P-{_short(merchant.id)}-{str(ch.id).replace('-', '')[:8].upper()}", kind="plan",
                      issued_at=ch.created_at, period=None, currency=ch.currency,
                      lines=[Line(f"BukkaPay {names.get(ch.plan_code, ch.plan_code.title())} plan — {what}", 1,
                                  Decimal(ch.amount))],
                      note="Paid from your BukkaPay business balance.")
        if ch.credit and Decimal(ch.credit) > 0:
            inv.lines.append(Line("Credit for unused days on your previous plan", 1, -Decimal(ch.credit)))
        out.append(inv)
    return out


async def fee_months(db: AsyncSession, merchant: Merchant) -> list[dict]:
    """Fees BukkaPay kept, per month and currency (closed and current months), with the payments they came from."""
    month = func.date_trunc("month", JournalEntry.posted_at)
    rows = (await db.execute(
        select(month.label("m"), LedgerAccount.currency, func.sum(JournalLine.credit - JournalLine.debit),
               func.count(func.distinct(JournalEntry.id)))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(JournalEntry.kind.in_(PAYMENT_KINDS), JournalEntry.details["merchant_id"].astext == str(merchant.id),
               LedgerAccount.code.like("revenue:%"))
        .group_by("m", LedgerAccount.currency).order_by(month.desc()))).all()
    return [{"period": m.strftime("%Y-%m"), "currency": ccy, "fees": Decimal(total or 0), "payments": int(n)}
            for m, ccy, total, n in rows if Decimal(total or 0) > 0]


async def fee_statements(db: AsyncSession, merchant: Merchant, *, closed_only: bool = True) -> list[Invoice]:
    this_month = datetime.now(UTC).strftime("%Y-%m")
    out = []
    for row in await fee_months(db, merchant):
        if closed_only and row["period"] >= this_month:
            continue
        y, m = map(int, row["period"].split("-"))
        end = date(y + (m == 12), m % 12 + 1, 1)
        out.append(Invoice(
            number=f"BKP-F-{_short(merchant.id)}-{row['period'].replace('-', '')}-{row['currency']}", kind="fees",
            issued_at=datetime(end.year, end.month, 1, tzinfo=UTC), period=row["period"], currency=row["currency"],
            lines=[Line(f"BukkaPay transaction fees — {date(y, m, 1):%B %Y}", row["payments"], row["fees"])],
            note="Deducted from each payment when it was received; nothing more is due."))
    return out


async def all_invoices(db: AsyncSession, merchant: Merchant) -> list[Invoice]:
    docs = await plan_invoices(db, merchant) + await fee_statements(db, merchant)
    return sorted(docs, key=lambda d: d.issued_at, reverse=True)


async def find(db: AsyncSession, merchant: Merchant, number: str) -> Invoice | None:
    return next((d for d in await all_invoices(db, merchant) if d.number == number.upper()), None)


# ─── PDF ────────────────────────────────────────────────────────────────────


def render_pdf(merchant: Merchant, inv: Invoice, *, owner_email: str | None = None) -> bytes:
    from reportlab.lib.colors import HexColor  # type: ignore[import-untyped]
    from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
    from reportlab.pdfgen import canvas  # type: ignore[import-untyped]

    primary, dark, muted, line_c, band = (HexColor("#7C3AED"), HexColor("#1A1A2E"), HexColor("#6B7280"),
                                          HexColor("#E5E7EB"), HexColor("#F3F0FF"))
    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"BukkaPay {inv.number}")
    c.setFillColor(primary)
    c.rect(0, h - 90, w, 90, fill=1, stroke=0)
    c.setFillColor(HexColor("#FFFFFF"))
    c.setFont("Helvetica-Bold", 26)
    c.drawString(48, h - 52, "BukkaPay")
    c.setFont("Helvetica", 10)
    c.drawString(48, h - 72, "Powering your digital world  ·  bukkapay.com")
    c.setFont("Helvetica-Bold", 16)
    title = "INVOICE" if inv.kind == "plan" else "FEE STATEMENT"
    c.drawRightString(w - 48, h - 52, title)
    c.setFont("Helvetica", 10)
    c.drawRightString(w - 48, h - 72, inv.number)

    y = h - 130
    c.setFillColor(dark)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(48, y, "BILLED TO")
    c.drawString(w / 2 + 10, y, "DETAILS")
    c.setFont("Helvetica", 10)
    billed = [merchant.business_name, f"Business ID {str(merchant.id)[:8].upper()}"] + ([owner_email] if owner_email else [])
    for i, text in enumerate(billed):
        c.drawString(48, y - 16 - i * 14, text)
    details = [f"Issued: {inv.issued_at:%d %B %Y}", f"Currency: {inv.currency}"]
    if inv.period:
        y_, m_ = map(int, inv.period.split("-"))
        details.append(f"Period: {date(y_, m_, 1):%B %Y}")
    details.append(f"Status: {inv.status.upper()}")
    for i, text in enumerate(details):
        c.drawString(w / 2 + 10, y - 16 - i * 14, text)

    top = y - 100
    c.setFillColor(band)
    c.rect(48, top - 22, w - 96, 22, fill=1, stroke=0)
    c.setFillColor(dark)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(58, top - 15, "Description")
    c.drawRightString(w - 170, top - 15, "Payments" if inv.kind == "fees" else "Qty")
    c.drawRightString(w - 58, top - 15, f"Amount ({inv.currency})")
    c.setFont("Helvetica", 10)
    row_y = top - 40
    for ln in inv.lines:
        c.drawString(58, row_y, ln.description[:70])
        c.drawRightString(w - 170, row_y, str(ln.quantity))
        c.drawRightString(w - 58, row_y, f"{ln.amount:,.2f}")
        c.setStrokeColor(line_c)
        c.line(48, row_y - 8, w - 48, row_y - 8)
        row_y -= 26
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(w - 170, row_y - 6, "Total")
    c.drawRightString(w - 58, row_y - 6, f"{inv.currency} {inv.total:,.2f}")
    c.setFillColor(HexColor("#16A34A"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(48, row_y - 40, "PAID" if inv.status == "paid" else inv.status.upper())
    c.setFillColor(muted)
    c.setFont("Helvetica", 9)
    c.drawString(48, row_y - 58, inv.note)
    c.drawString(48, 60, "Questions about this document? Merchant dashboard → Help & support, quoting the number above.")
    c.drawString(48, 46, "BukkaPay — merchant.bukkapay.com")
    c.showPage()
    c.save()
    return buf.getvalue()


# ─── sending ────────────────────────────────────────────────────────────────


async def _send(db: AsyncSession, merchant: Merchant, inv: Invoice) -> bool:
    """Email one document to the owner, once. Returns True if it was sent now."""
    from sqlalchemy.dialects.postgresql import insert

    from app.integrations import email_brand as eb
    from app.integrations.resend_client import send_resend_email
    from app.models.merchant_statements import MerchantStatementSend
    from app.models.user import User

    claimed = (await db.execute(insert(MerchantStatementSend).values(
        id=uuid.uuid4(), merchant_id=merchant.id, number=inv.number, kind=inv.kind, sent_at=datetime.now(UTC))
        .on_conflict_do_nothing(index_elements=["merchant_id", "number"]).returning(MerchantStatementSend.id))
    ).scalar_one_or_none()
    if claimed is None:
        return False
    owner = await db.get(User, merchant.user_id)
    if owner is None or not owner.email:
        return False
    what = "invoice" if inv.kind == "plan" else "fee statement"
    url = f"https://merchant.bukkapay.com/m/{merchant.id}/plan"
    html = eb.layout(eb.heading(f"Your BukkaPay {what} {inv.number}")
                     + eb.paragraph(f"{eb.esc(merchant.business_name)} · {inv.currency} {inv.total:,.2f} · "
                                    f"{eb.esc(inv.note)}")
                     + eb.button("View in your dashboard", url), preheader=f"BukkaPay {what} {inv.number}")
    text = f"Your BukkaPay {what} {inv.number}: {inv.currency} {inv.total:,.2f}. {inv.note}\n{url}"
    await send_resend_email(to=owner.email, subject=f"BukkaPay {what} {inv.number}", html=html, text=text,
                            attachments=[{"filename": f"{inv.number}.pdf",
                                          "content": base64.b64encode(render_pdf(merchant, inv, owner_email=owner.email)).decode()}])
    return True


async def send_plan_invoice(db: AsyncSession, merchant: Merchant, charge_id) -> None:
    """Called after a plan charge succeeds (never blocks the charge)."""
    marker = str(charge_id).replace("-", "")[:8].upper()
    inv = next((d for d in await plan_invoices(db, merchant) if d.number.endswith(marker)), None)
    if inv is not None:
        await _send(db, merchant, inv)


async def send_monthly_fee_statements(db: AsyncSession, *, limit: int = 500) -> int:
    """Worker job (daily): last month's fee statement for every business that paid fees, emailed once."""
    sent = 0
    first = datetime.now(UTC).replace(day=1)
    last_month = (date(first.year - (first.month == 1), (first.month - 2) % 12 + 1, 1)).strftime("%Y-%m")
    ids = (await db.execute(select(func.distinct(JournalEntry.details["merchant_id"].astext))
                            .where(JournalEntry.kind.in_(PAYMENT_KINDS)).limit(limit))).scalars().all()
    for mid in ids:
        try:
            merchant = await db.get(Merchant, uuid.UUID(mid)) if mid else None
        except ValueError:
            merchant = None
        if merchant is None:
            continue
        for inv in await fee_statements(db, merchant):
            if inv.period == last_month:  # only the month just closed; older ones stay in the dashboard
                sent += int(await _send(db, merchant, inv))
    return sent
