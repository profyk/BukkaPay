"""Sponsor-bank rail (app.banking): ISO 20022 pain.001 files from waiting bank payouts, pain.002 status reports and
camt.053 statements applied back as payout events — paid, rejected (refunded), returned after payment (refunded) —
statement closing balances recorded for proof of reserve, files never applied twice, hostile XML refused, and the
rail only used where BANK_RAIL_COUNTRIES enables it."""
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.banking import iso20022 as iso
from app.core.config import get_settings
from app.db.base import get_session_factory
from app.models.ledger import CustodianBalanceSnapshot
from app.models.platform import Custodian
from app.payouts import rails
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_payouts import _confirm, _quote, _recipient, _run_outbox, _sender, _status

NS2 = "urn:iso:std:iso:20022:tech:xsd:pain.002.001.03"
NS53 = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"


@pytest.fixture
def za_bank_rail(monkeypatch):
    monkeypatch.setattr(get_settings(), "bank_rail_countries", "ZA")


async def _bank_account(client: AsyncClient, admin: dict, number: str) -> dict:
    async with get_session_factory()() as db:
        c = Custodian(name=f"Sponsor Bank {uuid.uuid4().hex[:6]}", country_code="ZA", institution_type="bank",
                      status="active")
        db.add(c)
        await db.commit()
        cid = str(c.id)
    r = await client.post("/api/admin/bank-rail/accounts", json={
        "custodianId": cid, "purpose": "payouts", "currency": "ZAR", "accountName": "BukkaPay (Pty) Ltd Trust",
        "accountNumber": number, "branchCode": "051001", "countryCode": "ZA"}, headers=admin["headers"])
    assert r.status_code == 201, r.text
    return r.json()


def pain002(original: str, rows: list[tuple[str, str, str | None]], *, group: str | None = None) -> bytes:
    txs = "".join(
        f"<TxInfAndSts><OrgnlEndToEndId>{ref}</OrgnlEndToEndId><TxSts>{sts}</TxSts>"
        + (f"<StsRsnInf><Rsn><Cd>{why}</Cd></Rsn><AddtlInf>Account closed</AddtlInf></StsRsnInf>" if why else "")
        + "</TxInfAndSts>" for ref, sts, why in rows)
    pmt = f"<OrgnlPmtInfAndSts><OrgnlPmtInfId>{original}-1</OrgnlPmtInfId>{txs}</OrgnlPmtInfAndSts>" if rows else ""
    return (f'<?xml version="1.0"?><Document xmlns="{NS2}"><CstmrPmtStsRpt><GrpHdr><MsgId>STS-{uuid.uuid4().hex[:10]}'
            f"</MsgId><CreDtTm>2026-12-08T10:00:00</CreDtTm></GrpHdr><OrgnlGrpInfAndSts><OrgnlMsgId>{original}</OrgnlMsgId>"
            f"<OrgnlMsgNmId>pain.001.001.03</OrgnlMsgNmId>{f'<GrpSts>{group}</GrpSts>' if group else ''}"
            f"</OrgnlGrpInfAndSts>{pmt}</CstmrPmtStsRpt></Document>").encode()


def camt053(account: str, closing: str, entries: list[tuple[str, str, str, bool]]) -> bytes:
    def ntry(ref, amount, ind, ret):
        rtr = "<RtrInf><Rsn><Cd>AC04</Cd></Rsn></RtrInf>" if ret else ""
        return (f'<Ntry><Amt Ccy="ZAR">{amount}</Amt><CdtDbtInd>{ind}</CdtDbtInd><Sts>BOOK</Sts>'
                f"<BookgDt><Dt>2026-12-08</Dt></BookgDt><NtryDtls><TxDtls><Refs><EndToEndId>{ref}</EndToEndId></Refs>"
                f"{rtr}</TxDtls></NtryDtls></Ntry>")
    return (f'<?xml version="1.0"?><Document xmlns="{NS53}"><BkToCstmrStmt><GrpHdr><MsgId>STM-{uuid.uuid4().hex[:10]}'
            f"</MsgId><CreDtTm>2026-12-08T23:00:00</CreDtTm></GrpHdr><Stmt><Id>S1</Id><Acct><Id><Othr><Id>{account}</Id>"
            f"</Othr></Id><Ccy>ZAR</Ccy></Acct><Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>"
            f'<Amt Ccy="ZAR">{closing}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-12-08</Dt></Dt></Bal>'
            + "".join(ntry(*e) for e in entries) + "</Stmt></BkToCstmrStmt></Document>").encode()


def test_pain001_structure_iban_and_clearing_codes():
    xml = iso.build_pain001(
        message_id="BKP-TEST-1", created_at=datetime(2026, 12, 8, 9, 0, tzinfo=UTC), initiator="BukkaPay",
        currency="ZAR", execution_date=date(2026, 12, 8),
        debtor=iso.Party("BukkaPay Trust", "62000000001", clearing_code="051001"),
        transfers=[iso.CreditTransfer("PO-AAA", Decimal("200.00"), "ZAR", iso.Party("Thandi Mokoena", "62012345678",
                                                                                    clearing_code="250655"), "BukkaPay PO-AAA"),
                   iso.CreditTransfer("PO-BBB", Decimal("10.50"), "ZAR", iso.Party("Émile & Sons <ok>", "DE89370400440532013000",
                                                                                   bic="COBADEFFXXX"), "x")])
    ns = {"p": iso.PAIN001_NS}
    root = ET.fromstring(xml)
    assert root.find("p:CstmrCdtTrfInitn/p:GrpHdr/p:NbOfTxs", ns).text == "2"
    assert root.find("p:CstmrCdtTrfInitn/p:GrpHdr/p:CtrlSum", ns).text == "210.50"
    txs = root.findall("p:CstmrCdtTrfInitn/p:PmtInf/p:CdtTrfTxInf", ns)
    assert txs[0].find("p:CdtrAgt/p:FinInstnId/p:ClrSysMmbId/p:MmbId", ns).text == "250655"
    assert txs[0].find("p:CdtrAcct/p:Id/p:Othr/p:Id", ns).text == "62012345678"
    assert txs[1].find("p:CdtrAcct/p:Id/p:IBAN", ns).text == "DE89370400440532013000"
    assert txs[1].find("p:CdtrAgt/p:FinInstnId/p:BIC", ns).text == "COBADEFFXXX"
    assert "<" not in txs[1].find("p:Cdtr/p:Nm", ns).text and "&" not in txs[1].find("p:Cdtr/p:Nm", ns).text
    with pytest.raises(iso.Iso20022Error):  # mixed currencies
        iso.build_pain001(message_id="M", created_at=datetime.now(UTC), initiator="B", currency="ZAR",
                          execution_date=date.today(), debtor=iso.Party("B", "1", clearing_code="1"),
                          transfers=[iso.CreditTransfer("A", Decimal("1.00"), "USD", iso.Party("X", "1", clearing_code="1"), "r")])


def test_hostile_or_wrong_files_are_refused():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><Document><CstmrPmtStsRpt/></Document>'
    with pytest.raises(iso.Iso20022Error, match="DTD"):
        iso.parse_pain002(bomb)
    with pytest.raises(iso.Iso20022Error, match="Expected a camt.053"):
        iso.parse_camt053(pain002("X", []))
    with pytest.raises(iso.Iso20022Error, match="Not valid XML"):
        iso.parse_pain002(b"<Document><oops></Document>")


async def test_rail_is_used_only_where_enabled(monkeypatch):
    assert rails.code_for_country("ZA", "bank") != "bank"
    monkeypatch.setattr(get_settings(), "bank_rail_countries", "ZA")
    assert rails.code_for_country("ZA", "bank") == "bank"
    assert rails.code_for_country("ZA", "mobile_wallet") != "bank"  # wallets stay on their own rails
    assert rails.code_for_country("BW", "bank") != "bank"


async def test_file_status_report_and_statement_end_to_end(client: AsyncClient, admin: dict, za_bank_rail):
    acct = await _bank_account(client, admin, f"6200{uuid.uuid4().int % 10**7:07d}")
    users = []
    for amount in (20_000, 15_000, 5_000):  # R200 paid, R150 rejected, R50 paid then returned
        u = await _sender(client, "1000.00")
        rcp = await _recipient(client, u)
        q = await _quote(client, u, rcp["id"], amount)
        assert (await _confirm(client, u, q["id"])).status_code == 200
        users.append((u, q))
    await _run_outbox()
    refs = []
    for u, q in users:
        p = await _status(client, u, q["id"])
        assert p["status"] == "submitted", p
        refs.append(p["reference"])
    async with get_session_factory()() as db:
        from app.models.payouts import Payout

        used = (await db.execute(select(Payout.rail).where(Payout.reference.in_(refs)))).scalars().all()
        assert used == ["bank"] * 3  # the sponsor bank, not the PSP rail

    overview = (await client.get("/api/admin/bank-rail/overview", headers=admin["headers"])).json()
    assert overview["enabledCountries"] == ["ZA"] and overview["waiting"].get("ZAR", 0) >= 3
    r = await client.post("/api/admin/bank-rail/files", json={"currency": "ZAR", "accountId": acct["id"]},
                          headers=admin["headers"])
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["payoutCount"] >= 3
    xml = (await client.get(f"/api/admin/bank-rail/files/{f['id']}/xml", headers=admin["headers"])).content
    for ref in refs:
        assert f"<EndToEndId>{ref}</EndToEndId>".encode() in xml
    again = await client.post("/api/admin/bank-rail/files", json={"currency": "ZAR", "accountId": acct["id"]},
                              headers=admin["headers"])
    assert again.status_code == 409  # nothing left waiting: a payout joins one file only

    # The bank: first paid, second rejected, third accepted (settles later).
    report = pain002(f["messageId"], [(refs[0], "ACSC", None), (refs[1], "RJCT", "AC04"), (refs[2], "ACCP", None)])
    r = await client.post("/api/admin/bank-rail/imports", json={"kind": "pain002", "xml": report.decode()},
                          headers=admin["headers"])
    assert r.status_code == 201, r.text
    assert (await client.post("/api/admin/bank-rail/imports", json={"kind": "pain002", "xml": report.decode()},
                              headers=admin["headers"])).status_code == 409  # never applied twice
    (u0, q0), (u1, q1), (u2, q2) = users
    assert (await _status(client, u0, q0["id"]))["status"] == "paid"
    assert (await _status(client, u1, q1["id"]))["status"] in ("failed", "reversed")
    assert await card_balance(u1["card_id"]) == Decimal("1000.00")  # rejected: refunded in full
    assert (await _status(client, u2, q2["id"]))["status"] == "processing"

    # The statement: refs[2] booked (paid), then returned by the recipient's bank the same day.
    stmt = camt053(acct["accountNumber"], "125000.00", [(refs[2], "50.00", "DBIT", False),
                                                         (refs[2], "50.00", "CRDT", True),
                                                         ("SOMETHING-ELSE", "999.00", "CRDT", False)])
    r = await client.post("/api/admin/bank-rail/imports", json={"kind": "camt053", "xml": stmt.decode()},
                          headers=admin["headers"])
    assert r.status_code == 201, r.text
    part = r.json()["summary"]["statements"][0]
    assert part["matchedAccount"] is True and part["closingBalance"] == "125000.00" and part["unmatched"] == 1
    assert (await _status(client, u2, q2["id"]))["status"] in ("returned", "reversed")
    assert await card_balance(u2["card_id"]) == Decimal("1000.00")  # returned: refunded in full
    async with get_session_factory()() as db:
        snap = (await db.execute(select(CustodianBalanceSnapshot).where(
            CustodianBalanceSnapshot.custodian_id == uuid.UUID(acct["custodianId"])))).scalar_one()
        assert snap.balance == Decimal("125000.00") and snap.source == "statement"
        # Proof of reserve sums every custodian's latest balance: don't leave this test bank's R125 000 behind.
        await db.delete(snap)
        await db.commit()
    detail = (await client.get(f"/api/admin/bank-rail/files/{f['id']}", headers=admin["headers"])).json()
    assert detail["status"] == "partially_accepted"
    await assert_ledger_consistent()


async def test_whole_file_rejection_fails_every_payout(client: AsyncClient, admin: dict, za_bank_rail):
    acct = await _bank_account(client, admin, f"6300{uuid.uuid4().int % 10**7:07d}")
    u = await _sender(client, "500.00")
    q = await _quote(client, u, (await _recipient(client, u))["id"], 10_000)
    await _confirm(client, u, q["id"])
    await _run_outbox()
    f = (await client.post("/api/admin/bank-rail/files", json={"currency": "ZAR", "accountId": acct["id"]},
                           headers=admin["headers"])).json()
    r = await client.post("/api/admin/bank-rail/imports", json={"kind": "pain002", "xml": pain002(f["messageId"], [],
                                                                                                    group="RJCT").decode()},
                          headers=admin["headers"])
    assert r.status_code == 201, r.text
    assert (await _status(client, u, q["id"]))["status"] in ("failed", "reversed")
    assert await card_balance(u["card_id"]) == Decimal("500.00")
    await assert_ledger_consistent()


async def test_quote_fails_over_to_the_next_rail_before_money_moves(client: AsyncClient, za_bank_rail, monkeypatch):
    from app.payouts.bank_rail import BankFileRail

    assert rails.candidates("ZA", "bank")[0] == "bank" and len(rails.candidates("ZA", "bank")) >= 2

    async def _down(self, **kw):
        raise rails.RailUnavailable("bank host unreachable")

    monkeypatch.setattr(BankFileRail, "quote", _down)
    u = await _sender(client, "300.00")
    q = await _quote(client, u, (await _recipient(client, u))["id"], 10_000)
    async with get_session_factory()() as db:
        from app.models.payouts import Payout

        rail = (await db.execute(select(Payout.rail).where(Payout.id == uuid.UUID(q["id"])))).scalar_one()
    assert rail == get_settings().payout_rail  # the bank was down: the next rail carries it

    async def _also_down(self, **kw):
        raise rails.RailUnavailable("down too")

    monkeypatch.setattr(type(rails.by_code(get_settings().payout_rail)), "quote", _also_down)
    r = await client.post("/api/payouts/quote", json={"sourceWalletId": u["card_id"], "recipientId": q["recipientId"]
                                                      if "recipientId" in q else (await _recipient(client, u))["id"],
                                                      "amount": 10_000}, headers=u["headers"])
    assert r.status_code == 503  # no rail can carry it: refused at the quote
    assert await card_balance(u["card_id"]) == Decimal("300.00")
