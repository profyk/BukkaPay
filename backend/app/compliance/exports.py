"""Regulatory export packs (ZIP of CSVs + a PDF), each recorded in compliance_exports with the SHA-256 of every file.

Download 3 — FICA compliance pack (period)
    cross_border_transactions.csv       transfers abroad: originator and beneficiary, corridor, amounts, FX, purpose
    internal_ledger_reconciliation.csv  client-money ledger per day per currency (opening, credits, debits, closing),
                                        then the position at export time: wallet balances vs ledger accounts vs lines
    aml_str_ctr_register.csv            the aml_alerts register: type, status, deadlines, filing references
    compliance_attestation_summary.pdf  totals, each file's SHA-256 and the pack's manifest hash, and the
                                        Compliance Officer's sign-off block
Download 4 — POPIA audit register (period)
    consent_log.csv, cross_border_disclosures.csv (s72), dsar_log.csv, incident_log.csv, kyc_access_log.csv
    popia_register_summary.pdf          totals, hashes, Information Officer sign-off block

Integrity: manifest_sha256 = SHA-256 over the lines "<sha256>  <filename>" (sorted by filename), the format
`sha256sum -c` reads. The PDF is drawn from the stored record, so re-printing it after sign-off shows the same
hashes; regenerating the pack later from changed data gives different hashes (and says so).
"""
from __future__ import annotations

import csv
import hashlib
import io
import zipfile
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.models.regulatory import ComplianceExport

MAX_DAYS = 366


def _window(start: date, end: date) -> tuple[datetime, datetime]:
    if end < start:
        raise ApiError("The period ends before it starts")
    if (end - start).days > MAX_DAYS:
        raise ApiError(f"Export at most {MAX_DAYS} days at a time")
    return datetime.combine(start, time.min, UTC), datetime.combine(end + timedelta(days=1), time.min, UTC)


def _csv(header: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else (v.isoformat() if isinstance(v, (datetime, date)) else v) for v in r])
    return buf.getvalue().encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest(files: dict[str, bytes]) -> tuple[dict[str, str], str, bytes]:
    hashes = {name: _sha(data) for name, data in files.items()}
    text = "".join(f"{hashes[n]}  {n}\n" for n in sorted(hashes))
    return hashes, _sha(text.encode()), text.encode()


def _money(v) -> str:
    return f"{Decimal(str(v or 0)):.2f}"


# ─── Download 3: FICA compliance pack ──────────────────────────────────────


async def _cross_border(db: AsyncSession, a: datetime, b: datetime) -> tuple[bytes, dict]:
    from app.kyc import records
    from app.models.payouts import Payout, PayoutRecipient
    from app.models.user import User

    rows: list[list] = []
    counts: dict[str, int] = defaultdict(int)
    sums: dict[str, Decimal] = defaultdict(Decimal)
    q = (select(Payout, PayoutRecipient, User).join(PayoutRecipient, PayoutRecipient.id == Payout.recipient_id)
         .join(User, User.id == Payout.user_id)
         .where(Payout.created_at >= a, Payout.created_at < b, Payout.status.notin_(("quoted", "expired")))
         .order_by(Payout.created_at))
    for p, r, u in (await db.execute(q)).all():
        sub = await records.latest(db, u.id)
        corridor = f"ZA→{p.country} {p.send_currency}→{p.receive_currency}"
        send = Decimal(p.send_amount) / 100
        rows.append([p.reference, p.created_at, p.completed_at, p.status, p.rail, p.method,
                     u.kyc_full_name or u.name, u.wallet_id, (sub.document_type if sub else u.kyc_document_type),
                     (records.document_number(sub) if sub else None) or u.kyc_document_number, u.residence_country,
                     f"{r.first_name} {r.last_name}", r.country, r.bank_name or r.operator, r.bank_code,
                     r.account_number or r.msisdn, corridor, p.send_currency, _money(send),
                     _money(Decimal(p.fee_amount) / 100), p.fx_rate, p.receive_currency,
                     _money(Decimal(p.receive_amount) / 100), p.purpose or "", p.provider_reference])
        counts[corridor] += 1
        sums[corridor] += send
    header = ["reference", "created_at", "completed_at", "status", "rail", "method",
              "originator_name", "originator_wallet_id", "originator_id_type", "originator_id_number",
              "originator_country", "beneficiary_name", "beneficiary_country", "beneficiary_institution",
              "beneficiary_institution_code", "beneficiary_account", "corridor", "send_currency", "send_amount",
              "fee", "fx_rate", "receive_currency", "receive_amount", "purpose_code", "provider_reference"]
    return _csv(header, rows), {k: {"count": counts[k], "send": _money(sums[k])} for k in counts}


async def _reconciliation(db: AsyncSession, a: datetime, b: datetime) -> tuple[bytes, dict]:
    from app.models.ledger import JournalLine, LedgerAccount
    from app.models.platform import ReconciliationRun
    from app.models.wallet import WalletCard

    client = LedgerAccount.category.in_(("customer", "merchant"))
    opening = dict((await db.execute(
        select(LedgerAccount.currency, func.coalesce(func.sum(JournalLine.credit - JournalLine.debit), 0))
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(client, JournalLine.created_at < a).group_by(LedgerAccount.currency))).all())
    day = func.date_trunc("day", JournalLine.created_at)
    moves = (await db.execute(
        select(day, LedgerAccount.currency, func.sum(JournalLine.credit), func.sum(JournalLine.debit),
               func.count(func.distinct(JournalLine.entry_id)))
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(client, JournalLine.created_at >= a, JournalLine.created_at < b)
        .group_by(day, LedgerAccount.currency).order_by(day, LedgerAccount.currency))).all()
    runs = defaultdict(list)
    for r in (await db.execute(select(ReconciliationRun).where(
            ReconciliationRun.kind == "ledger_integrity", ReconciliationRun.started_at >= a,
            ReconciliationRun.started_at < b))).scalars():
        runs[r.started_at.date()].append(r.status)
    balance = {k: Decimal(v) for k, v in opening.items()}
    rows: list[list] = []
    for d, ccy, credits, debits, entries in moves:
        o = balance.get(ccy, Decimal(0))
        c = o + Decimal(credits or 0) - Decimal(debits or 0)
        balance[ccy] = c
        rows.append(["daily", d.date().isoformat(), ccy, _money(o), _money(credits), _money(debits),
                     _money(Decimal(credits or 0) - Decimal(debits or 0)), _money(c), entries,
                     ";".join(runs.get(d.date(), [])) or "", "", "", "", ""])
    # The position at export time: three independent totals that must agree.
    wallets = dict((await db.execute(select(WalletCard.currency, func.coalesce(func.sum(WalletCard.balance), 0))
                                     .group_by(WalletCard.currency))).all())
    accounts = dict((await db.execute(select(LedgerAccount.currency, func.coalesce(func.sum(LedgerAccount.balance), 0))
                                      .where(LedgerAccount.category == "customer")
                                      .group_by(LedgerAccount.currency))).all())
    lines = dict((await db.execute(
        select(LedgerAccount.currency, func.coalesce(func.sum(JournalLine.credit - JournalLine.debit), 0))
        .join(LedgerAccount, LedgerAccount.id == JournalLine.account_id)
        .where(LedgerAccount.category == "customer").group_by(LedgerAccount.currency))).all())
    mismatches = 0
    now = datetime.now(UTC).isoformat()
    for ccy in sorted(set(wallets) | set(accounts) | set(lines)):
        w, acc, ln = (Decimal(x.get(ccy, 0)) for x in (wallets, accounts, lines))
        diff = w - acc
        mismatches += int(diff != 0 or acc != ln)
        rows.append(["position", now, ccy, "", "", "", "", "", "", "", _money(w), _money(acc), _money(ln), _money(diff)])
    header = ["row_type", "date", "currency", "ledger_opening", "ledger_credits", "ledger_debits", "ledger_net",
              "ledger_closing", "journal_entries", "integrity_runs", "wallet_total", "ledger_account_total",
              "ledger_lines_total", "difference_wallet_vs_ledger"]
    return _csv(header, rows), {"days": len({r[1] for r in rows if r[0] == "daily"}), "mismatches": mismatches}


async def _aml_register(db: AsyncSession, a: datetime, b: datetime) -> tuple[bytes, dict]:
    from sqlalchemy import or_

    from app.models.regulatory import AmlAlert

    alerts = (await db.execute(select(AmlAlert).where(or_(
        (AmlAlert.created_at >= a) & (AmlAlert.created_at < b),
        (AmlAlert.filed_at >= a) & (AmlAlert.filed_at < b))).order_by(AmlAlert.created_at))).scalars().all()
    rows: list[list] = []
    totals: dict[str, int] = defaultdict(int)
    for x in alerts:
        on_time = None if not x.filed_at or not x.due_at else ("yes" if x.filed_at <= x.due_at else "LATE")
        rows.append([x.reference, x.report_type or "undecided", x.status, x.source, x.rule, x.user_id,
                     _money(x.amount) if x.amount is not None else "", x.currency, x.aware_at, x.due_at,
                     x.decided_by, x.decided_at, x.fic_reference, x.filed_at, x.filed_by, on_time,
                     ";".join(x.indicators or []), x.xml_sha256, x.dismissal_reason])
        totals[f"{x.report_type or 'undecided'}:{x.status}"] += 1
        if on_time == "LATE":
            totals["late_filings"] += 1
    header = ["reference", "report_type", "status", "source", "rule", "customer_id", "amount", "currency",
              "aware_at", "due_at", "decided_by", "decided_at", "fic_reference", "filed_at", "filed_by",
              "filed_on_time", "indicators", "goaml_xml_sha256", "dismissal_reason"]
    return _csv(header, rows), dict(totals)


async def fica_pack(db: AsyncSession, start: date, end: date, *, by: str, by_name: str) -> tuple[bytes, ComplianceExport]:
    a, b = _window(start, end)
    cb, cb_totals = await _cross_border(db, a, b)
    rec, rec_totals = await _reconciliation(db, a, b)
    aml, aml_totals = await _aml_register(db, a, b)
    files = {"cross_border_transactions.csv": cb, "internal_ledger_reconciliation.csv": rec,
             "aml_str_ctr_register.csv": aml}
    hashes, manifest_sha, manifest_text = manifest(files)
    rows = {n: max(0, d.count(b"\n") - 1) for n, d in files.items()}
    export = ComplianceExport(kind="fica_pack", period_start=start, period_end=end, files=hashes,
                              manifest_sha256=manifest_sha, generated_by=by[:80],
                              totals={"crossBorder": cb_totals, "reconciliation": rec_totals, "aml": aml_totals,
                                      "rows": rows, "generatedByName": by_name})
    db.add(export)
    await db.flush()
    pdf = attestation_pdf(export)
    return _zip({**files, "compliance_attestation_summary.pdf": pdf, "SHA256SUMS.txt": manifest_text}), export


# ─── Download 4: POPIA audit register ──────────────────────────────────────


async def popia_register(db: AsyncSession, start: date, end: date, *, by: str, by_name: str
                         ) -> tuple[bytes, ComplianceExport]:
    from app.models.kyc import KycAccessLog, KycSubmission
    from app.models.regulatory import CrossBorderPartner, DsarRequest, PrivacyIncident
    from app.models.user import User

    a, b = _window(start, end)
    consents: list[list] = []
    for uid, at in (await db.execute(select(User.id, User.terms_accepted_at).where(
            User.terms_accepted_at >= a, User.terms_accepted_at < b))).all():
        consents.append([uid, "terms_and_privacy_policy", "signup", "app", at, ""])
    for s in (await db.execute(select(KycSubmission).where(KycSubmission.consent_at >= a,
                                                           KycSubmission.consent_at < b))).scalars():
        consents.append([s.user_id, "identity_verification_biometric_and_cross_border", s.consent_version,
                         s.method, s.consent_at, s.id])
    consents.sort(key=lambda r: str(r[4]))
    consent_csv = _csv(["data_subject_id", "consent_type", "notice_version", "channel", "given_at", "record_id"],
                       consents)
    partners = (await db.execute(select(CrossBorderPartner).order_by(CrossBorderPartner.name))).scalars().all()
    partner_csv = _csv(["partner", "role", "countries", "data_categories", "purpose", "s72_ground",
                        "agreement_reference", "agreement_signed_on", "last_reviewed_on", "status", "notes"],
                       [[p.name, p.role, ";".join(p.countries or []), ";".join(p.data_categories or []), p.purpose,
                         p.s72_ground, p.agreement_reference, p.agreement_signed_on, p.last_reviewed_on, p.status,
                         p.notes] for p in partners])
    dsars = (await db.execute(select(DsarRequest).where(DsarRequest.received_at >= a, DsarRequest.received_at < b)
                              .order_by(DsarRequest.received_at))).scalars().all()
    dsar_csv = _csv(["reference", "data_subject_id", "requester_name", "kind", "channel", "received_at",
                     "identity_verified_at", "due_at", "responded_at", "on_time", "status", "outcome",
                     "refusal_ground", "handled_by"],
                    [[d.reference, d.user_id, d.requester_name, d.kind, d.channel, d.received_at,
                      d.identity_verified_at, d.due_at, d.responded_at,
                      "" if not d.responded_at else ("yes" if d.responded_at <= d.due_at else "LATE"),
                      d.status, d.outcome, d.refusal_ground, d.handled_by] for d in dsars])
    incidents = (await db.execute(select(PrivacyIncident).where(PrivacyIncident.detected_at >= a,
                                                                PrivacyIncident.detected_at < b)
                                  .order_by(PrivacyIncident.detected_at))).scalars().all()
    incident_csv = _csv(["reference", "title", "severity", "status", "occurred_at", "detected_at", "contained_at",
                         "data_categories", "affected_count", "regulator_notified_at", "regulator_reference",
                         "subjects_notified_at", "not_notified_reason", "root_cause", "remediation", "closed_at"],
                        [[i.reference, i.title, i.severity, i.status, i.occurred_at, i.detected_at, i.contained_at,
                          ";".join(i.data_categories or []), i.affected_count, i.regulator_notified_at,
                          i.regulator_reference, i.subjects_notified_at, i.not_notified_reason, i.root_cause,
                          i.remediation, i.closed_at] for i in incidents])
    access = (await db.execute(select(KycAccessLog).where(KycAccessLog.created_at >= a, KycAccessLog.created_at < b)
                               .order_by(KycAccessLog.created_at))).scalars().all()
    access_csv = _csv(["at", "staff_id", "action", "data_subject_id", "submission_id", "document_id", "reason"],
                      [[x.created_at, x.admin_id, x.action, x.user_id, x.submission_id, x.document_id, x.reason]
                       for x in access])
    files = {"consent_log.csv": consent_csv, "cross_border_disclosures.csv": partner_csv, "dsar_log.csv": dsar_csv,
             "incident_log.csv": incident_csv, "kyc_access_log.csv": access_csv}
    hashes, manifest_sha, manifest_text = manifest(files)
    totals = {"consents": len(consents), "partners": len(partners),
              "partnersPendingReview": sum(1 for p in partners if p.status == "pending_review"),
              "dsars": len(dsars), "dsarsLate": sum(1 for d in dsars if d.responded_at and d.responded_at > d.due_at),
              "dsarsOpen": sum(1 for d in dsars if d.status in ("received", "verifying", "in_progress")),
              "incidents": len(incidents),
              "incidentsNotifiedToRegulator": sum(1 for i in incidents if i.regulator_notified_at),
              "imageAccesses": len(access), "rows": {n: max(0, d.count(b"\n") - 1) for n, d in files.items()},
              "generatedByName": by_name}
    export = ComplianceExport(kind="popia_register", period_start=start, period_end=end, files=hashes,
                              manifest_sha256=manifest_sha, generated_by=by[:80], totals=totals)
    db.add(export)
    await db.flush()
    return _zip({**files, "popia_register_summary.pdf": attestation_pdf(export),
                 "SHA256SUMS.txt": manifest_text}), export


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


# ─── the attestation PDF (drawn from the stored export record) ─────────────


def attestation_pdf(export: ComplianceExport) -> bytes:
    from reportlab.lib import colors  # type: ignore[import-untyped]
    from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
    from reportlab.lib.styles import getSampleStyleSheet  # type: ignore[import-untyped]
    from reportlab.lib.units import mm  # type: ignore[import-untyped]
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # type: ignore[import-untyped]

    fica = export.kind == "fica_pack"
    styles = getSampleStyleSheet()
    mono = styles["Code"].clone("mono", fontSize=7, leading=9)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title="Compliance attestation summary" if fica else "POPIA register",
                            author="BukkaPay")
    story: list = []
    title = "FICA compliance attestation summary" if fica else "POPIA audit register — summary"
    story += [Paragraph(f"BukkaPay — {title}", styles["Title"]),
              Paragraph(f"Period: {export.period_start} to {export.period_end} &nbsp;·&nbsp; "
                        f"Generated {export.generated_at:%Y-%m-%d %H:%M} UTC by "
                        f"{export.totals.get('generatedByName') or export.generated_by} &nbsp;·&nbsp; Export id {export.id}",
                        styles["Normal"]), Spacer(1, 6 * mm)]

    def table(data, widths=None):
        t = Table(data, colWidths=widths, hAlign="LEFT")
        t.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8), ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                               ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF8"))]))
        return t

    tot = export.totals or {}
    if fica:
        story.append(Paragraph("Transfers abroad by corridor", styles["Heading3"]))
        cb = tot.get("crossBorder") or {}
        story.append(table([["Corridor", "Transfers", "Sent"]] + [[k, v["count"], v["send"]] for k, v in sorted(cb.items())]
                           or [["Corridor", "Transfers", "Sent"], ["none", 0, "0.00"]]))
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph("Client-money reconciliation", styles["Heading3"]))
        rec = tot.get("reconciliation") or {}
        story.append(Paragraph(f"Days with ledger activity: {rec.get('days', 0)}. Currencies where wallet balances, "
                               f"ledger accounts and ledger lines disagree at export time: "
                               f"<b>{rec.get('mismatches', 0)}</b>.", styles["Normal"]))
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph("FIC reporting register (CTR / STR / SAR)", styles["Heading3"]))
        aml = {k: v for k, v in (tot.get("aml") or {}).items() if k != "late_filings"}
        story.append(table([["Type : status", "Count"]] + [[k, v] for k, v in sorted(aml.items())]
                           or [["Type : status", "Count"], ["none", 0]]))
        story.append(Paragraph(f"Reports filed after the statutory deadline: <b>{(tot.get('aml') or {}).get('late_filings', 0)}</b>.",
                               styles["Normal"]))
    else:
        rows = [["Consents recorded", tot.get("consents", 0)], ["Cross-border partners (s72)", tot.get("partners", 0)],
                ["… pending review", tot.get("partnersPendingReview", 0)], ["Data subject requests", tot.get("dsars", 0)],
                ["… answered late", tot.get("dsarsLate", 0)], ["… still open", tot.get("dsarsOpen", 0)],
                ["Security compromises", tot.get("incidents", 0)],
                ["… notified to the Information Regulator", tot.get("incidentsNotifiedToRegulator", 0)],
                ["Staff openings of identity images", tot.get("imageAccesses", 0)]]
        story.append(table([["Measure", "Count"]] + rows))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("Export integrity (SHA-256)", styles["Heading3"]))
    counts = tot.get("rows") or {}
    story.append(table([["File", "Rows", "SHA-256"]] +
                       [[n, counts.get(n, ""), Paragraph(h, mono)] for n, h in sorted((export.files or {}).items())],
                       widths=[62 * mm, 14 * mm, 98 * mm]))
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f"Manifest SHA-256 (SHA256SUMS.txt): <font face='Courier'>{export.manifest_sha256}</font>",
                           styles["Normal"]))
    story.append(Paragraph("Check: <font face='Courier'>sha256sum -c SHA256SUMS.txt</font>", styles["Normal"]))
    story.append(Spacer(1, 8 * mm))
    officer = "Compliance Officer (FICA s42A)" if fica else "Information Officer (POPIA s55)"
    story.append(Paragraph(f"Sign-off — {officer}", styles["Heading3"]))
    story.append(Paragraph("I confirm that I have reviewed these records for the period and that, to the best of my "
                           "knowledge, they are complete and accurate.", styles["Normal"]))
    story.append(Spacer(1, 4 * mm))
    if export.signed_off_at:
        story.append(table([["Signed off electronically by", "Date (UTC)", "Manifest SHA-256 signed"],
                            [export.signed_off_name or export.signed_off_by, f"{export.signed_off_at:%Y-%m-%d %H:%M}",
                             Paragraph(export.manifest_sha256, mono)]], widths=[55 * mm, 30 * mm, 89 * mm]))
    else:
        story.append(table([["Name", "Signature", "Date"], ["", "", ""]], widths=[60 * mm, 70 * mm, 44 * mm]))
        story.append(Paragraph("Not yet signed off electronically.", styles["Italic"]))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("Confidential. Contains personal information and FICA reporting records: handle under "
                           "BukkaPay's access controls. Do not disclose that a report was made to the FIC (FICA s29).",
                           styles["Italic"]))
    doc.build(story)
    return buf.getvalue()


async def sign_off(db: AsyncSession, export_id: str, *, by: str, name: str, manifest_sha256: str) -> ComplianceExport:
    import uuid

    try:
        export = await db.get(ComplianceExport, uuid.UUID(export_id), with_for_update=True)
    except ValueError:
        export = None
    if export is None or export.kind == "goaml_xml":
        raise ApiError("Export not found", status_code=404)
    if export.signed_off_at:
        raise ApiError("This export is already signed off", status_code=409)
    if manifest_sha256.strip().lower() != export.manifest_sha256:
        raise ApiError("The manifest hash doesn't match this export: sign off the exact files you reviewed")
    if len(name.strip()) < 3:
        raise ApiError("Enter your full name for the sign-off")
    export.signed_off_by, export.signed_off_name, export.signed_off_at = by[:80], name.strip()[:200], datetime.now(UTC)
    await db.flush()
    return export


async def history(db: AsyncSession, kind: str | None = None, limit: int = 100) -> list[dict]:
    q = select(ComplianceExport).order_by(ComplianceExport.generated_at.desc()).limit(limit)
    if kind:
        q = q.where(ComplianceExport.kind == kind)
    return [{"id": str(e.id), "kind": e.kind, "periodStart": e.period_start.isoformat() if e.period_start else None,
             "periodEnd": e.period_end.isoformat() if e.period_end else None, "files": e.files,
             "manifestSha256": e.manifest_sha256, "totals": e.totals, "generatedBy": e.generated_by,
             "generatedAt": e.generated_at.isoformat(), "signedOffBy": e.signed_off_name,
             "signedOffAt": e.signed_off_at.isoformat() if e.signed_off_at else None}
            for e in (await db.execute(q)).scalars()]
