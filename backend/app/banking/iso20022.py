"""ISO 20022 messages for the sponsor-bank rail.

    pain.001.001.03   Customer Credit Transfer Initiation — the payment file BukkaPay gives the bank
    pain.002.001.03   Customer Payment Status Report     — the bank's accept / reject per payment
    camt.053.001.02   Bank to Customer Statement         — end-of-day statement: booked debits, returns, balances

Version 03 / 02 are what banks in Southern and West Africa accept for host-to-host and corporate-portal uploads;
later versions keep the same elements used here. Parsing is namespace-agnostic (banks send either version prefix)
and refuses DTDs / entities: ISO 20022 messages never carry them, so any that do are rejected unread.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

PAIN001_NS = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"
MAX_BYTES = 5 * 1024 * 1024
IBAN_RE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")
BIC_RE = re.compile(r"^[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?$")
# Characters every ISO 20022 bank accepts in names and references (the SWIFT "x" character set).
_SAFE = re.compile(r"[^A-Za-z0-9/\-?:().,'+ ]")


class Iso20022Error(ValueError):
    """The file isn't a message this module can read or write (shown to the admin as is)."""


# ─── pain.001: payment file ────────────────────────────────────────────────


@dataclass(frozen=True)
class Party:
    name: str
    account: str              # IBAN or the bank's account number
    bic: str | None = None
    clearing_code: str | None = None  # national branch / clearing code when there's no BIC


@dataclass(frozen=True)
class CreditTransfer:
    end_to_end_id: str        # our payout reference: comes back in pain.002 and camt.053
    amount: Decimal
    currency: str
    creditor: Party
    remittance: str


def clean(text: str | None, limit: int) -> str:
    return _SAFE.sub(" ", (text or "").strip())[:limit].strip() or "-"


def _account(parent: ET.Element, tag: str, number: str, currency: str | None = None) -> None:
    acct = ET.SubElement(parent, tag)
    ident = ET.SubElement(acct, "Id")
    compact = number.replace(" ", "").upper()
    if IBAN_RE.match(compact):
        ET.SubElement(ident, "IBAN").text = compact
    else:
        ET.SubElement(ET.SubElement(ident, "Othr"), "Id").text = clean(number, 34).replace(" ", "")
    if currency:
        ET.SubElement(acct, "Ccy").text = currency


def _agent(parent: ET.Element, tag: str, party: Party) -> None:
    fin = ET.SubElement(ET.SubElement(parent, tag), "FinInstnId")
    if party.bic and BIC_RE.match(party.bic.upper()):
        ET.SubElement(fin, "BIC").text = party.bic.upper()
    elif party.clearing_code:
        ET.SubElement(ET.SubElement(fin, "ClrSysMmbId"), "MmbId").text = clean(party.clearing_code, 35)
    else:
        raise Iso20022Error(f"{party.name}: a BIC or a branch / clearing code is needed")


def _money(value: Decimal) -> str:
    if value <= 0 or value != value.quantize(Decimal("0.01")):
        raise Iso20022Error("Amounts must be positive with at most 2 decimals")
    return f"{value:.2f}"


def build_pain001(*, message_id: str, created_at: datetime, initiator: str, debtor: Party, currency: str,
                  execution_date: date, transfers: list[CreditTransfer]) -> bytes:
    """One payment-information block (one debtor account, one currency, one execution date)."""
    if not transfers:
        raise Iso20022Error("A payment file needs at least one payment")
    if any(t.currency != currency for t in transfers):
        raise Iso20022Error("Every payment in a file must be in the debtor account's currency")
    if len({t.end_to_end_id for t in transfers}) != len(transfers):
        raise Iso20022Error("Duplicate end-to-end references in one file")
    total = sum((t.amount for t in transfers), Decimal("0"))
    doc = ET.Element("Document", {"xmlns": PAIN001_NS})
    root = ET.SubElement(doc, "CstmrCdtTrfInitn")
    hdr = ET.SubElement(root, "GrpHdr")
    ET.SubElement(hdr, "MsgId").text = clean(message_id, 35)
    ET.SubElement(hdr, "CreDtTm").text = created_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    ET.SubElement(hdr, "NbOfTxs").text = str(len(transfers))
    ET.SubElement(hdr, "CtrlSum").text = _money(total)
    ET.SubElement(ET.SubElement(hdr, "InitgPty"), "Nm").text = clean(initiator, 70)

    pmt = ET.SubElement(root, "PmtInf")
    ET.SubElement(pmt, "PmtInfId").text = clean(message_id + "-1", 35)
    ET.SubElement(pmt, "PmtMtd").text = "TRF"
    ET.SubElement(pmt, "BtchBookg").text = "false"  # one statement line per payout, so each can be matched
    ET.SubElement(pmt, "NbOfTxs").text = str(len(transfers))
    ET.SubElement(pmt, "CtrlSum").text = _money(total)
    ET.SubElement(ET.SubElement(ET.SubElement(pmt, "PmtTpInf"), "SvcLvl"), "Cd").text = "NURG"
    ET.SubElement(pmt, "ReqdExctnDt").text = execution_date.isoformat()
    ET.SubElement(ET.SubElement(pmt, "Dbtr"), "Nm").text = clean(debtor.name, 70)
    _account(pmt, "DbtrAcct", debtor.account, currency)
    _agent(pmt, "DbtrAgt", debtor)
    ET.SubElement(pmt, "ChrgBr").text = "SLEV"
    for t in transfers:
        tx = ET.SubElement(pmt, "CdtTrfTxInf")
        pid = ET.SubElement(tx, "PmtId")
        ET.SubElement(pid, "InstrId").text = clean(t.end_to_end_id, 35)
        ET.SubElement(pid, "EndToEndId").text = clean(t.end_to_end_id, 35)
        ET.SubElement(ET.SubElement(tx, "Amt"), "InstdAmt", {"Ccy": t.currency}).text = _money(t.amount)
        _agent(tx, "CdtrAgt", t.creditor)
        ET.SubElement(ET.SubElement(tx, "Cdtr"), "Nm").text = clean(t.creditor.name, 70)
        _account(tx, "CdtrAcct", t.creditor.account)
        ET.SubElement(ET.SubElement(tx, "RmtInf"), "Ustrd").text = clean(t.remittance, 140)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(doc, encoding="utf-8")


# ─── parsing (pain.002, camt.053) ──────────────────────────────────────────


def _parse(data: bytes) -> ET.Element:
    if len(data) > MAX_BYTES:
        raise Iso20022Error("The file is larger than 5 MB")
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise Iso20022Error("Files with a DTD or entities are refused (ISO 20022 messages never contain them)")
    try:
        return ET.fromstring(data)
    except ET.ParseError as e:
        raise Iso20022Error(f"Not valid XML: {e}") from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        if el is None:
            return None
        el = next((c for c in el if _local(c.tag) == name), None)
    return el


def _children(el: ET.Element | None, name: str) -> list[ET.Element]:
    return [] if el is None else [c for c in el if _local(c.tag) == name]


def _text(el: ET.Element | None, *path: str) -> str | None:
    found = _child(el, *path) if path else el
    return found.text.strip() if found is not None and found.text else None


def _amount(el: ET.Element | None) -> tuple[Decimal, str | None]:
    if el is None or not el.text:
        raise Iso20022Error("An amount is missing")
    try:
        return Decimal(el.text.strip()), el.get("Ccy")
    except InvalidOperation:
        raise Iso20022Error(f"Invalid amount {el.text!r}") from None


def _message_kind(root: ET.Element) -> tuple[str, ET.Element]:
    body = root if _local(root.tag) != "Document" else next(iter(root), None)
    if body is None:
        raise Iso20022Error("Empty document")
    return _local(body.tag), body


@dataclass(frozen=True)
class PaymentStatus:
    end_to_end_id: str
    status: str            # paid | processing | failed
    code: str              # the bank's TxSts (ACSC, ACCP, RJCT…)
    reason: str | None = None


@dataclass
class StatusReport:
    message_id: str | None
    original_message_id: str | None
    group_status: str | None
    payments: list[PaymentStatus] = field(default_factory=list)


# TxSts / GrpSts → our payout event. ACSC = settled at the creditor's bank; the rest of the accepted codes mean the
# bank has taken it on (we keep waiting for ACSC or the statement); RJCT = refused, nothing paid.
_STATUS = {"ACSC": "paid", "ACCC": "paid", "ACCP": "processing", "ACTC": "processing", "ACSP": "processing",
           "ACWC": "processing", "PDNG": "processing", "RCVD": "processing", "RJCT": "failed"}


def _reason(el: ET.Element) -> str | None:
    rsn = _child(el, "StsRsnInf")
    if rsn is None:
        return None
    code = _text(rsn, "Rsn", "Cd") or _text(rsn, "Rsn", "Prtry")
    info = " ".join(_text(i) or "" for i in _children(rsn, "AddtlInf")).strip()
    return " — ".join(x for x in (code, info) if x) or None


def parse_pain002(data: bytes) -> StatusReport:
    kind, body = _message_kind(_parse(data))
    if kind != "CstmrPmtStsRpt":
        raise Iso20022Error(f"Expected a pain.002 status report, got {kind}")
    grp = _child(body, "OrgnlGrpInfAndSts")
    report = StatusReport(message_id=_text(body, "GrpHdr", "MsgId"), original_message_id=_text(grp, "OrgnlMsgId"),
                          group_status=_text(grp, "GrpSts"))
    txs = [tx for p in _children(body, "OrgnlPmtInfAndSts") for tx in _children(p, "TxInfAndSts")]
    for tx in txs:
        e2e, code = _text(tx, "OrgnlEndToEndId"), (_text(tx, "TxSts") or "").upper()
        if not e2e or code not in _STATUS:
            continue
        report.payments.append(PaymentStatus(e2e, _STATUS[code], code, _reason(tx)))
    return report


@dataclass(frozen=True)
class StatementEntry:
    end_to_end_id: str | None
    amount: Decimal
    currency: str | None
    direction: str          # debit | credit
    booked: bool
    is_return: bool
    booking_date: date | None
    reason: str | None = None


@dataclass
class Statement:
    message_id: str | None
    account: str | None
    currency: str | None
    closing_balance: Decimal | None
    closing_date: date | None
    entries: list[StatementEntry] = field(default_factory=list)


def _date(el: ET.Element | None) -> date | None:
    raw = _text(el, "Dt") or _text(el, "DtTm")
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def parse_camt053(data: bytes) -> list[Statement]:
    kind, body = _message_kind(_parse(data))
    if kind != "BkToCstmrStmt":
        raise Iso20022Error(f"Expected a camt.053 statement, got {kind}")
    msg_id = _text(body, "GrpHdr", "MsgId")
    out = []
    for stmt in _children(body, "Stmt"):
        acct = _child(stmt, "Acct")
        number = _text(acct, "Id", "IBAN") or _text(acct, "Id", "Othr", "Id")
        s = Statement(message_id=msg_id, account=number.replace(" ", "") if number else None,
                      currency=_text(acct, "Ccy"), closing_balance=None, closing_date=None)
        for bal in _children(stmt, "Bal"):
            if (_text(bal, "Tp", "CdOrPrtry", "Cd") or "").upper() == "CLBD":
                amt, ccy = _amount(_child(bal, "Amt"))
                s.closing_balance = -amt if (_text(bal, "CdtDbtInd") or "").upper() == "DBIT" else amt
                s.closing_date, s.currency = _date(_child(bal, "Dt")), s.currency or ccy
        for ntry in _children(stmt, "Ntry"):
            amt, ccy = _amount(_child(ntry, "Amt"))
            direction = "debit" if (_text(ntry, "CdtDbtInd") or "").upper() == "DBIT" else "credit"
            booked = (_text(ntry, "Sts") or _text(ntry, "Sts", "Cd") or "BOOK").upper() == "BOOK"
            details: list[ET.Element | None] = [tx for d in _children(ntry, "NtryDtls") for tx in _children(d, "TxDtls")]
            if not details:
                details = [None]  # an entry without transaction details still counts
            for tx in details:
                e2e = _text(tx, "Refs", "EndToEndId") if tx is not None else None
                rtr = _child(tx, "RtrInf") if tx is not None else None
                reason = (_text(rtr, "Rsn", "Cd") or _text(rtr, "Rsn", "Prtry")) if rtr is not None else None
                tx_amt = _child(tx, "AmtDtls", "TxAmt", "Amt") if tx is not None else None
                value, cur = _amount(tx_amt) if tx_amt is not None else (amt, ccy)
                if e2e and e2e.upper() == "NOTPROVIDED":
                    e2e = None
                s.entries.append(StatementEntry(e2e, value, cur, direction, booked, rtr is not None,
                                                _date(_child(ntry, "BookgDt")), reason))
        out.append(s)
    if not out:
        raise Iso20022Error("The statement has no Stmt block")
    return out
