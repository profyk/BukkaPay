"""Governance documents generated from the live configuration (Downloads 1 and 2).

Download 1  YYYYMMDD_RMCP.pdf          FICA s42 Risk Management and Compliance Programme: a DRAFT built from
                                       BukkaPay's actual products, tiers, limits, corridors, monitoring rules and
                                       reporting set-up. The RMCP must be reviewed, completed and approved by the
                                       board (FICA s42) before it is relied on; the approval block stays blank here.
Download 2  YYYYMMDD_POPIA_PAIA.pdf    the published Privacy Policy, the s72 cross-border transfer assessment (from
                                       the partner register), the Information Officer register and the PAIA manual.
Both are recorded in compliance_exports with their SHA-256.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.regulatory import ComplianceExport


def _styles():
    from reportlab.lib.styles import getSampleStyleSheet  # type: ignore[import-untyped]

    return getSampleStyleSheet()


def _inline(text: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", text)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)


def markdown_flowables(md: str) -> list:
    """Enough Markdown for the legal templates: headings, bullets, tables as text, paragraphs."""
    from reportlab.platypus import Paragraph, Spacer  # type: ignore[import-untyped]

    st = _styles()
    out: list = []
    para: list[str] = []

    def flush():
        if para:
            out.append(Paragraph(_inline(" ".join(para)), st["BodyText"]))
            para.clear()

    for raw in md.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", line)
        if m:
            flush()
            out.append(Paragraph(_inline(m.group(2)), st[{1: "Heading1", 2: "Heading2", 3: "Heading3"}.get(len(m.group(1)), "Heading4")]))
            continue
        b = re.match(r"^\s*[-*]\s+(.*)", line)
        if b:
            flush()
            out.append(Paragraph(_inline(b.group(1)), st["BodyText"], bulletText="•"))
            continue
        if line.startswith("|"):
            flush()
            if not re.match(r"^\|[\s:|-]+\|$", line):
                out.append(Paragraph(_inline(" · ".join(c.strip() for c in line.strip("|").split("|"))), st["BodyText"]))
            continue
        para.append(line.strip())
    flush()
    out.append(Spacer(1, 6))
    return out


def _table(rows, widths=None):
    from reportlab.lib import colors  # type: ignore[import-untyped]
    from reportlab.platypus import Paragraph, Table, TableStyle  # type: ignore[import-untyped]

    st = _styles()["BodyText"].clone("cell", fontSize=8, leading=10)
    t = Table([[Paragraph(_inline(str(c)), st) for c in r] for r in rows], colWidths=widths, hAlign="LEFT", repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8ECF8")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _pdf(title: str, story: list) -> bytes:
    from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
    from reportlab.lib.units import mm  # type: ignore[import-untyped]
    from reportlab.platypus import SimpleDocTemplate  # type: ignore[import-untyped]

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title=title, author="BukkaPay").build(story)
    return buf.getvalue()


async def _record(db: AsyncSession, kind: str, name: str, data: bytes, by: str, totals: dict) -> ComplianceExport:
    sha = hashlib.sha256(data).hexdigest()
    export = ComplianceExport(kind=kind, files={name: sha}, manifest_sha256=sha, generated_by=by[:80], totals=totals,
                              period_end=date.today())
    db.add(export)
    await db.flush()
    return export


# ─── Download 1: RMCP ──────────────────────────────────────────────────────


async def rmcp(db: AsyncSession, *, by: str, by_name: str) -> tuple[bytes, str, ComplianceExport]:
    from reportlab.platypus import PageBreak, Paragraph, Spacer  # type: ignore[import-untyped]

    from app.agents.aml import CASH_THRESHOLD
    from app.legal import service as legal
    from app.models.platform import Country, TransactionLimit
    from app.models.trade_compliance import BopCode

    s = get_settings()
    st = _styles()
    details, _ = await legal.get_details(db)
    countries = (await db.execute(select(Country.code, Country.name, Country.status)
                                  .where(Country.status.in_(("live", "pilot"))).order_by(Country.code))).all()
    limits = (await db.execute(select(TransactionLimit).order_by(TransactionLimit.product, TransactionLimit.kyc_level)
                               .limit(60))).scalars().all()
    bops = (await db.execute(select(BopCode).where(BopCode.active.is_(True)).order_by(BopCode.code))).scalars().all()
    corridors = (await db.execute(select(func.count()).select_from(BopCode))).scalar_one()
    today = datetime.now(UTC)
    name = f"{today:%Y%m%d}_RMCP.pdf"
    org = details.legal_name or details.trading_name or "BukkaPay"
    story: list = [
        Paragraph(f"{org} — Risk Management and Compliance Programme (FICA section 42)", st["Title"]),
        Paragraph(f"DRAFT generated from system configuration on {today:%d %B %Y} by {by_name}. It describes the "
                  "controls the BukkaPay platform enforces today. It must be reviewed, completed and approved by the "
                  "board of directors before it is adopted, and reviewed at least annually.", st["Italic"]),
        Spacer(1, 8),
    ]
    sections: list[tuple[str, list]] = [
        ("1. Purpose and scope", [
            f"This programme sets out how {org} identifies, assesses, monitors, mitigates and manages the risk that its "
            "products and services are used for money laundering, terrorist financing or proliferation financing, and how "
            "it meets its obligations under the Financial Intelligence Centre Act (FICA), the MLTFC Regulations and the "
            "directives and guidance of the Financial Intelligence Centre (FIC). It applies to all staff, agents and "
            "outsourced operators."]),
        ("2. Products, channels and delivery", [
            "Digital wallets: an international USD wallet and local-currency wallets per country, held on an internal "
            "double-entry ledger with client money safeguarded at partner banks.",
            "Domestic and cross-border trade payments, with an internal ledger trade escrow "
            "(HELD_IN_ESCROW → RELEASED_ON_MILESTONE) and supplier invoices.",
            "Transfers abroad through payout partners, reported with SARB Balance of Payments categories via the "
            "Authorised Dealer.",
            "Cash in / cash out at registered agents; card top-ups; payment links; merchant QR payments.",
            "Channels are non-face-to-face (mobile and web), which is reflected in the customer risk assessment."]),
        ("3. Countries and corridors", [
            "Countries open for customers: " + (", ".join(f"{c} ({n}, {st_})" for c, n, st_ in countries) or "none yet") + ".",
            f"BoP categories configured: {corridors}. Cross-border payments are allowed only on categories the "
            "compliance team has verified against the Authorised Dealer's BoP reporting manual."]),
        ("4. Risk assessment", [
            "Customer risk is rated low / medium / high on each customer and business record, from: customer type and "
            "tier, products used, countries and corridors, transaction size and pattern, screening results "
            "(sanctions and PEP), and the ownership structure of businesses. A high rating forces enhanced due "
            "diligence on every trade payment.",
            "Product and channel risks are documented in section 2; geographic risk uses the configured high-risk "
            "country list and FATF publications."]),
        ("5. Customer due diligence: progressive tiers", [
            f"Tier 1 (individual basic): identity number and selfie verified; local wallet and trade payments up to "
            f"R{s.tier1_daily_limit_zar:,.0f} a day and R{s.tier1_monthly_limit_zar:,.0f} a month.",
            f"Tier 2 (individual full / sole trader): Tier 1 plus a liveness-checked biometric verification, verified "
            f"residential address and verified source of funds; cross-border payments within the SARB single "
            f"discretionary allowance (R{s.sarb_sda_zar:,.0f} a year), and up to R{s.sarb_fia_zar:,.0f} more with a "
            "verified SARS Tax Compliance Status PIN.",
            f"Tier 3 (verified trade business): approved KYB, CIPC registration verified, SARS tax number, proof of the "
            f"company bank account, directors, and every beneficial owner holding "
            f"{s.beneficial_ownership_threshold_percent}% or more (or controlling otherwise) identified, verified and "
            "screened.",
            "Identity records, consents and every staff access to identity images are kept under the retention rules in "
            "section 9."]),
        ("6. Enhanced due diligence and pre-approved corporate limits", [
            f"Trade payments are never refused for size; they are routed. A payment of R{s.trade_edd_threshold_zar:,.0f} "
            "or more, a first high-value payment, a payment above the business's pre-approved limits, a high-risk "
            "customer, a screening hit or an exceeded SARB allowance goes to the Priority Compliance Review queue "
            "(PENDING_EDD_REVIEW). The reviewer's decision, time, reasons and the documents reviewed are recorded "
            "permanently.",
            "Required evidence: a commercial or pro-forma invoice for every trade payment; a BoP category for every "
            "cross-border payment; source of funds for first-time high-value, high-risk or over-limit payments.",
            "The Compliance Officer may assign a verified Tier 3 business a per-trade and monthly pre-approved limit. "
            "Repeat payments to an existing beneficiary within those limits are approved automatically unless an AML "
            "or sanctions rule triggers.",
            f"Advance import payments open a post-import tracker: the bill of lading or airway bill and the SARS SAD 500 "
            f"are due {s.customs_docs_due_days} days after payment, with reminders; overdue documents raise an alert."]),
        ("7. Screening and targeted financial sanctions", [
            "Customers, businesses and beneficial owners are screened against sanctions and PEP lists at onboarding "
            "and periodically; payout recipients are screened before a transfer. A potential match stops automatic "
            "processing and opens a compliance case."]),
        ("8. Monitoring and reporting to the FIC", [
            f"Cash threshold reports: every single cash transaction in excess of R{CASH_THRESHOLD['ZAR']:,.2f} "
            "(FICA s28), within 3 days. Aggregated cash, structuring and cycling are assessed for STRs.",
            "Suspicious and unusual transaction / activity reports (FICA s29) within 15 business days of becoming "
            "aware; terrorist property reports (s28A) as Guidance Note 6A requires.",
            "Reports are filed through goAML from the FIC reporting register; each filing reference is recorded. "
            "Tipping-off is prohibited and the register is visible to compliance roles only."]),
        ("9. Record keeping", [
            "Customer due diligence and transaction records are kept for at least five years after the business "
            "relationship ends or the transaction is concluded (FICA s22–s24), longer under a legal hold. Identity "
            "records cannot be deleted; they are destroyed only after the retention period (POPIA s14)."]),
        ("10. Governance, training and review", [
            "The Compliance Officer (FICA s42A) owns this programme, reports to the board, and approves pre-approved "
            "limits and EDD decisions. Staff receive AML/CFT training at onboarding and annually. The programme is "
            "reviewed at least annually and after any material change in products, countries or regulation."]),
    ]
    for heading, paras in sections:
        story.append(Paragraph(heading, st["Heading2"]))
        story += [Paragraph(_inline(p), st["BodyText"]) for p in paras]
    if limits:
        story.append(Paragraph("Annex A — configured transaction limits", st["Heading2"]))
        story.append(_table([["Product", "Country", "Currency", "KYC level", "Per transaction", "Daily"]] +
                            [[x.product, x.country_code or "all", x.currency or "all", x.kyc_level,
                              x.per_transaction_max or "—", x.daily_max or "—"] for x in limits]))
    if bops:
        story.append(Paragraph("Annex B — BoP categories", st["Heading2"]))
        story.append(_table([["Code", "Description", "Direction", "Verified", "Customs tracker"]] +
                            [[b.code, b.description, b.direction, "yes" if b.verified else "NO — not usable",
                              "yes" if b.advance_import else "no"] for b in bops]))
    story += [PageBreak(), Paragraph("Board approval", st["Heading2"]),
              _table([["Approved by (name, role)", "Signature", "Date"], ["", "", ""], ["", "", ""]]),
              Paragraph("Compliance Officer (FICA s42A)", st["Heading3"]),
              _table([["Name", "Signature", "Date"], ["", "", ""]])]
    data = _pdf("Risk Management and Compliance Programme", story)
    export = await _record(db, "rmcp", name, data, by, {"generatedByName": by_name, "countries": len(countries)})
    return data, name, export


# ─── Download 2: POPIA and PAIA governance pack ────────────────────────────


S72_GROUNDS = {"adequate_law": "s72(1)(a): the recipient is subject to a law giving adequate protection",
               "binding_agreement": "s72(1)(a): binding corporate rules or agreement giving adequate protection",
               "consent": "s72(1)(b): the data subject consents",
               "contract_with_subject": "s72(1)(c): necessary for a contract with the data subject",
               "contract_in_interest": "s72(1)(d): contract concluded in the data subject's interest",
               "benefit_of_subject": "s72(1)(e): for the data subject's benefit",
               "to_be_confirmed": "NOT YET ASSESSED"}


async def popia_paia_pack(db: AsyncSession, *, by: str, by_name: str) -> tuple[bytes, str, ComplianceExport]:
    from reportlab.platypus import PageBreak, Paragraph, Spacer  # type: ignore[import-untyped]

    from app.legal import service as legal
    from app.models.regulatory import CrossBorderPartner

    st = _styles()
    details, _ = await legal.get_details(db)
    today = datetime.now(UTC)
    name = f"{today:%Y%m%d}_POPIA_PAIA.pdf"
    privacy = await legal.public_get(db, "privacy-policy")
    paia = await legal.public_get(db, "paia-manual")
    partners = (await db.execute(select(CrossBorderPartner).order_by(CrossBorderPartner.name))).scalars().all()
    pending = sum(1 for p in partners if p.s72_ground == "to_be_confirmed" or p.status == "pending_review")
    story: list = [Paragraph("BukkaPay — POPIA and PAIA governance pack", st["Title"]),
                   Paragraph(f"Generated {today:%d %B %Y} by {by_name}. Contents: 1 Privacy Policy · 2 Section 72 "
                             "cross-border transfer assessment · 3 Information Officer register · 4 PAIA manual.",
                             st["Italic"]), Spacer(1, 8)]
    story.append(Paragraph(f"1. Privacy Policy (version {privacy.get('version') or 'template'}, "
                           f"{privacy.get('reviewStatus')})", st["Heading1"]))
    story += markdown_flowables(privacy.get("body") or "")
    story += [PageBreak(), Paragraph("2. Section 72 cross-border transfer assessment", st["Heading1"]),
              Paragraph(f"{len(partners)} recipients outside South Africa recorded; {pending} not yet fully assessed "
                        "(listed as NOT YET ASSESSED — transfers to them need the Information Officer's review).",
                        st["BodyText"]),
              _table([["Recipient", "Role", "Countries", "Personal information", "Purpose", "Ground", "Agreement",
                       "Reviewed"]] +
                     [[p.name, p.role, ", ".join(p.countries or []) or "—", ", ".join(p.data_categories or []),
                       p.purpose, S72_GROUNDS.get(p.s72_ground, p.s72_ground), p.agreement_reference or "—",
                       p.last_reviewed_on or "—"] for p in partners])]
    story += [PageBreak(), Paragraph("3. Information Officer register", st["Heading1"]),
              _table([["Role", "Name", "Contact"],
                      ["Information Officer (POPIA s55, PAIA s17)", details.information_officer or "NOT RECORDED",
                       details.information_officer_email or details.privacy_email],
                      ["Privacy contact", "—", details.privacy_email],
                      ["Compliance (FICA s42A)", "—", details.compliance_email]]),
              Paragraph("The Information Officer must be registered with the Information Regulator before taking up "
                        "duties; record the registration reference with the company details.", st["BodyText"])]
    story += [PageBreak(), Paragraph(f"4. PAIA manual (version {paia.get('version') or 'template'})", st["Heading1"])]
    story += markdown_flowables(paia.get("body") or "")
    data = _pdf("POPIA and PAIA governance pack", story)
    export = await _record(db, "popia_paia_pack", name, data, by,
                           {"generatedByName": by_name, "partners": len(partners), "partnersPending": pending})
    return data, name, export
