"""Regulatory reporting: the FIC register (CTR/STR/SAR), goAML XML, the FICA pack, the POPIA register
(app.compliance, app.api.admin.regulatory)."""
import hashlib
import io
import uuid
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.compliance import deadlines
from app.db.base import get_session_factory
from app.models.regulatory import AmlAlert
from tests.conftest import TEST_PIN
from tests.test_network import signup
from tests.test_revenue_agents import _agent

BASE = "/api/admin/compliance"

# A schema that accepts any well-formed goAML <report> (stands in for the FIC XSD in tests), and one that the
# generated file can't satisfy.
PERMISSIVE_XSD = """<?xml version="1.0"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="report"><xs:complexType><xs:sequence>
    <xs:any processContents="skip" minOccurs="0" maxOccurs="unbounded"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:schema>"""
STRICT_XSD = """<?xml version="1.0"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="report"><xs:complexType><xs:sequence>
    <xs:element name="rentity_id" type="xs:int"/>
    <xs:any processContents="skip" minOccurs="0" maxOccurs="unbounded"/>
  </xs:sequence></xs:complexType></xs:element>
</xs:schema>"""

CODES = {"transmode": {"cash_in": "K", "cash_out": "K", "payout": "E", "journal": "E"},
         "funds": {"cash": "K", "electronic": "E"}, "id_type": {"national_id": "A", "passport": "B"},
         "account_type": {"wallet": "W"}, "gender": {"M": "M", "F": "F"},
         "address_type": {"residential": "H", "business": "B"}, "phone_contact_type": "B", "phone_comm_type": "M"}
SETTINGS = {"rentity_id": "4242", "reporting_person": {"first_name": "Lerato", "last_name": "Mokoena",
                                                        "email": "compliance@bukkapay.example",
                                                        "occupation": "Compliance Officer"},
            "location": {"address": "1 Example Street", "city": "Johannesburg", "country_code": "ZA"},
            "codes": CODES, "indicators": [{"code": "CIUT", "label": "Unusual cash"}]}


# ─── deadlines ─────────────────────────────────────────────────────────────


def test_south_african_business_day_deadlines():
    assert {date(2027, 3, 26), date(2027, 3, 29), date(2027, 3, 22)} <= deadlines.public_holidays(2027)  # Easter, 21 Mar on a Sunday
    aware = datetime(2026, 12, 14, 9, 0, tzinfo=deadlines.SAST)  # Monday
    # 15 business days, skipping 16 Dec, 25 Dec, 1 Jan and weekends → Thursday 7 Jan 2027.
    assert deadlines.due_for("STR", aware).date() == date(2027, 1, 7)
    friday = datetime(2026, 12, 11, 10, 0, tzinfo=deadlines.SAST)
    assert deadlines.due_for("CTR", friday).date() == date(2026, 12, 14)
    assert deadlines.due_for("TPR", friday) is None  # set from Guidance Note 6A, not guessed


# ─── the FIC register from cash at agents ──────────────────────────────────


async def _verified_customer(client: AsyncClient) -> dict:
    full = await signup(client, "ZA", kyc_level=3)
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE users SET created_at = now() - interval '90 days', kyc_document_number = "
                              "'8001015800089', kyc_document_type = 'national_id', kyc_full_name = 'Sipho Ndlovu' "
                              "WHERE id=:i"), {"i": uuid.UUID(full["user"]["id"])})
        await db.commit()
    return full


async def _alerts_for(user_id: str) -> list[AmlAlert]:
    async with get_session_factory()() as db:
        return list((await db.execute(select(AmlAlert).where(AmlAlert.user_id == uuid.UUID(user_id))
                                      .order_by(AmlAlert.created_at))).scalars())


async def test_cash_over_the_threshold_is_a_ctr_per_transaction(client: AsyncClient, admin: dict):
    owner, mid, agent_id = await _agent(client, admin, float_amount="300000.00")
    await client.patch(f"/api/admin/agents/{agent_id}", json={"dailyLimit": "200000"}, headers=admin["headers"])
    exactly = await _verified_customer(client)
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": exactly["user"]["username"],
                          "amount": "49999.99", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    assert not [a for a in await _alerts_for(exactly["user"]["id"]) if a.report_type == "CTR"]  # not IN EXCESS

    big = await _verified_customer(client)
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": big["user"]["username"],
                          "amount": "50000.00", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    ctr = [a for a in await _alerts_for(big["user"]["id"]) if a.report_type == "CTR"]
    assert len(ctr) == 1 and ctr[0].amount == Decimal("50000.00") and ctr[0].status == "open"
    assert ctr[0].transactions[0]["method"] == "cash" and ctr[0].transactions[0]["direction"] == "in"
    assert ctr[0].due_at - ctr[0].aware_at <= timedelta(days=4)

    # A second qualifying transaction the same day is its own CTR (no 24-hour de-duplication for reports).
    from app.agents import aml
    from app.models.revenue import Agent
    from app.models.user import User

    async with get_session_factory()() as db:
        await aml.monitor(db, customer=await db.get(User, uuid.UUID(big["user"]["id"])),
                          agent=await db.get(Agent, uuid.UUID(agent_id)), amount=Decimal("60000.00"),
                          kind="cash_in", currency="ZAR", reference="NOT-A-REAL-REF")
        await db.commit()
    assert len([a for a in await _alerts_for(big["user"]["id"]) if a.report_type == "CTR"]) == 2


# ─── goAML ─────────────────────────────────────────────────────────────────


async def _ctr_alert(client: AsyncClient, admin: dict) -> tuple[dict, str]:
    owner, mid, agent_id = await _agent(client, admin, float_amount="300000.00")
    await client.patch(f"/api/admin/agents/{agent_id}", json={"dailyLimit": "200000"}, headers=admin["headers"])
    customer = await _verified_customer(client)
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": customer["user"]["username"],
                          "amount": "50000.00", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    alert = next(a for a in await _alerts_for(customer["user"]["id"]) if a.report_type == "CTR")
    return customer, str(alert.id)


async def _settings(client: AsyncClient, admin: dict, xsd: str | None = PERMISSIVE_XSD) -> dict:
    r = await client.put(f"{BASE}/goaml-settings", json={"values": SETTINGS, "xsd": xsd, "xsdName": "test.xsd"},
                         headers=admin["headers"])
    assert r.status_code == 200, r.text
    return r.json()


async def test_goaml_ctr_file_is_built_validated_and_filed(client: AsyncClient, admin: dict):
    customer, alert_id = await _ctr_alert(client, admin)
    r = await client.put(f"{BASE}/goaml-settings", json={"values": {}, "xsd": ""}, headers=admin["headers"])
    assert r.json()["complete"] is False and r.json()["missing"]
    # Missing settings, reason and action → errors, not a file to upload.
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert out["ready"] is False and any("reason" in e for e in out["errors"])
    assert any("org id" in e or "reporting entity" in e for e in out["errors"])

    status = await _settings(client, admin)
    assert status["complete"] is True and status["xsdName"] == "test.xsd"
    r = await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={
        "reason": "Cash deposit above the CTR threshold.", "action": "Reported under section 28; no other action."},
        headers=admin["headers"])
    assert r.status_code == 200, r.text
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert out["errors"] == [] and out["schemaChecked"] and out["ready"], out
    xml = out["xml"]
    assert hashlib.sha256(xml.encode()).hexdigest() == out["sha256"]
    for needle in ("<report_code>CTR</report_code>", "<rentity_id>4242</rentity_id>", "<amount_local>50000.00",
                   "<from_funds_code>K</from_funds_code>", "<id_number>8001015800089</id_number>",
                   "<birthdate>1980-01-01T00:00:00</birthdate>", "<reason>Cash deposit"):
        assert needle in xml, needle
    assert xml.count("<transaction>") == 1 and "<to_account>" in xml and "<from_person>" in xml

    r = await client.post(f"{BASE}/aml-alerts/{alert_id}/filed", json={"ficReference": "FIC-2026-000123"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "filed", r.text
    # Filed reports are frozen: by the API and by the database.
    assert (await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={"reason": "x"},
                               headers=admin["headers"])).status_code == 409
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE aml_alerts SET reason='edited' WHERE id=:i"), {"i": uuid.UUID(alert_id)})
            await db.commit()


async def test_fic_schema_errors_block_filing(client: AsyncClient, admin: dict):
    _, alert_id = await _ctr_alert(client, admin)
    await _settings(client, admin, xsd=STRICT_XSD)
    await client.put(f"{BASE}/goaml-settings", json={"values": {**SETTINGS, "rentity_id": "BKP-ORG"}},
                     headers=admin["headers"])
    await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={"reason": "r", "action": "a"}, headers=admin["headers"])
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert not out["ready"] and any(e.startswith("FIC schema") for e in out["errors"]), out
    r = await client.post(f"{BASE}/aml-alerts/{alert_id}/filed", json={"ficReference": "FIC-1"}, headers=admin["headers"])
    assert r.status_code == 409
    r = await client.put(f"{BASE}/goaml-settings", json={"xsd": "<not-a-schema/>"}, headers=admin["headers"])
    assert r.status_code == 400


async def test_str_and_sar_rules(client: AsyncClient, admin: dict):
    await _settings(client, admin)
    customer = await _verified_customer(client)
    r = await client.post(f"{BASE}/aml-alerts", json={"userId": customer["user"]["id"], "reportType": "STR"},
                          headers=admin["headers"])
    assert r.status_code == 201, r.text
    alert_id = r.json()["id"]
    # An STR without completed transactions isn't fileable: make it a SAR (activity).
    await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={"reason": "Customer tried to split a deposit to avoid "
                       "reporting and withdrew when asked for the source of funds.", "action": "Relationship under review.",
                       "indicators": ["CIUT"]}, headers=admin["headers"])
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert any("SAR" in e for e in out["errors"])
    await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={"reportType": "SAR"}, headers=admin["headers"])
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert out["ready"], out
    assert "<activity>" in out["xml"] and "<transaction>" not in out["xml"] and "<indicator>CIUT</indicator>" in out["xml"]
    # A CTR needs a cash transaction over the threshold.
    r = await client.patch(f"{BASE}/aml-alerts/{alert_id}", json={"reportType": "CTR"}, headers=admin["headers"])
    out = (await client.post(f"{BASE}/aml-alerts/{alert_id}/goaml", headers=admin["headers"])).json()
    assert any("R49 999.99" in e for e in out["errors"])


async def test_dismissal_needs_a_reason_and_alerts_are_never_deleted(client: AsyncClient, admin: dict):
    customer = await _verified_customer(client)
    alert_id = (await client.post(f"{BASE}/aml-alerts", json={"userId": customer["user"]["id"]},
                                  headers=admin["headers"])).json()["id"]
    assert (await client.post(f"{BASE}/aml-alerts/{alert_id}/dismiss", json={"reason": "no"},
                              headers=admin["headers"])).status_code == 400
    r = await client.post(f"{BASE}/aml-alerts/{alert_id}/dismiss",
                          json={"reason": "Salary paid in cash by employer; verified payslips."}, headers=admin["headers"])
    assert r.json()["status"] == "dismissed"
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("DELETE FROM aml_alerts WHERE id=:i"), {"i": uuid.UUID(alert_id)})
            await db.commit()
    rows = (await client.get(f"{BASE}/aml-alerts", params={"status": "dismissed"}, headers=admin["headers"])).json()
    assert any(a["id"] == alert_id for a in rows["alerts"])


def test_customer_support_cannot_see_the_fic_register():
    from app.governance.permissions import ROLE_PERMISSIONS

    for role in ("customer_support", "merchant_support"):
        assert "compliance.view" not in ROLE_PERMISSIONS[role]
    assert "compliance.manage" in ROLE_PERMISSIONS["compliance_officer"]


# ─── Download 3 and 4 ──────────────────────────────────────────────────────


def _unzip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


async def test_fica_pack_hashes_and_sign_off(client: AsyncClient, admin: dict):
    await _ctr_alert(client, admin)
    today = date.today()
    r = await client.post(f"{BASE}/exports/fica-pack", json={"periodStart": str(today - timedelta(days=7)),
                                                            "periodEnd": str(today)}, headers=admin["headers"])
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip", r.text
    files = _unzip(r.content)
    assert set(files) == {"cross_border_transactions.csv", "internal_ledger_reconciliation.csv",
                          "aml_str_ctr_register.csv", "compliance_attestation_summary.pdf", "SHA256SUMS.txt"}
    sums = dict(line.split("  ")[::-1] for line in files["SHA256SUMS.txt"].decode().splitlines())
    for name, digest in sums.items():
        assert hashlib.sha256(files[name]).hexdigest() == digest
    assert hashlib.sha256(files["SHA256SUMS.txt"]).hexdigest() == r.headers["x-manifest-sha256"]
    assert files["compliance_attestation_summary.pdf"].startswith(b"%PDF")
    assert b"CTR" in files["aml_str_ctr_register.csv"]
    recon = files["internal_ledger_reconciliation.csv"].decode()
    position = [line for line in recon.splitlines() if line.startswith("position,") and ",ZAR," in line]
    assert position and position[0].endswith(",0.00")  # wallet balances == ledger
    export_id = r.headers["x-export-id"]
    bad = await client.post(f"{BASE}/exports/{export_id}/sign-off", json={"name": "Lerato Mokoena",
                            "manifestSha256": "0" * 64}, headers=admin["headers"])
    assert bad.status_code == 400
    ok = await client.post(f"{BASE}/exports/{export_id}/sign-off", json={"name": "Lerato Mokoena",
                           "manifestSha256": r.headers["x-manifest-sha256"]}, headers=admin["headers"])
    assert ok.status_code == 200 and ok.json()["signedOffBy"] == "Lerato Mokoena", ok.text
    again = await client.post(f"{BASE}/exports/{export_id}/sign-off", json={"name": "X Y Z",
                              "manifestSha256": r.headers["x-manifest-sha256"]}, headers=admin["headers"])
    assert again.status_code == 409
    pdf = await client.get(f"{BASE}/exports/{export_id}/summary.pdf", headers=admin["headers"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE compliance_exports SET manifest_sha256 = repeat('1', 64) WHERE id=:i"),
                             {"i": uuid.UUID(export_id)})
            await db.commit()
    assert (await client.post(f"{BASE}/exports/fica-pack", json={"periodStart": "2026-01-02",
                              "periodEnd": "2026-01-01"}, headers=admin["headers"])).status_code == 400


async def test_popia_registers_and_export(client: AsyncClient, admin: dict, user: dict):
    h = admin["headers"]
    d = (await client.post(f"{BASE}/popia/dsars", json={"userId": user["user"]["id"], "requesterName": "Test User",
                           "requesterContact": "test@example.com", "kind": "access", "channel": "email"}, headers=h)).json()
    assert d["dueAt"] and d["status"] == "received"
    r = await client.patch(f"{BASE}/popia/dsars/{d['id']}", json={"status": "completed", "outcome": "Sent a copy"},
                           headers=h)
    assert r.status_code == 400 and "identity" in r.json()["error"]  # verify the requester first
    r = await client.patch(f"{BASE}/popia/dsars/{d['id']}", json={"identityVerifiedAt": None, "outcome": "Sent a copy",
                           "status": "completed"}, headers=h)
    assert r.status_code == 200 and r.json()["respondedAt"], r.text

    inc = (await client.post(f"{BASE}/popia/incidents", json={"title": "Mis-sent email", "description": "One statement "
                             "emailed to the wrong address", "severity": "low", "dataCategories": ["statement"],
                             "affectedCount": 1}, headers=h)).json()
    r = await client.patch(f"{BASE}/popia/incidents/{inc['id']}", json={"status": "closed"}, headers=h)
    assert r.status_code == 400  # notification decision, root cause and remediation first
    r = await client.patch(f"{BASE}/popia/incidents/{inc['id']}", json={
        "status": "closed", "regulatorNotifiedAt": "2026-12-07T10:00:00Z", "subjectsNotifiedAt": "2026-12-07T11:00:00Z",
        "rootCause": "Wrong address typed", "remediation": "Address confirmation added"}, headers=h)
    assert r.status_code == 200 and r.json()["closedAt"], r.text

    p = (await client.post(f"{BASE}/popia/partners", json={"name": f"Test Partner {uuid.uuid4().hex[:6]}",
                           "purpose": "Testing", "dataCategories": ["name"]}, headers=h)).json()
    assert p["status"] == "pending_review" and p["s72Ground"] == "to_be_confirmed"
    r = await client.patch(f"{BASE}/popia/partners/{p['id']}", json={"status": "active"}, headers=h)
    assert r.status_code == 400
    r = await client.patch(f"{BASE}/popia/partners/{p['id']}", json={"status": "active", "countries": ["ie"],
                           "s72Ground": "binding_agreement", "agreementReference": "DPA 2026-01"}, headers=h)
    assert r.status_code == 200 and r.json()["countries"] == ["IE"], r.text

    today = date.today()
    r = await client.post(f"{BASE}/exports/popia-register", json={"periodStart": str(today - timedelta(days=1)),
                                                                 "periodEnd": str(today)}, headers=h)
    assert r.status_code == 200, r.text
    files = _unzip(r.content)
    assert {"consent_log.csv", "cross_border_disclosures.csv", "dsar_log.csv", "incident_log.csv",
            "kyc_access_log.csv", "popia_register_summary.pdf", "SHA256SUMS.txt"} == set(files)
    assert d["reference"].encode() in files["dsar_log.csv"] and b"DPA 2026-01" in files["cross_border_disclosures.csv"]
    assert b"terms_and_privacy_policy" in files["consent_log.csv"]
    history = (await client.get(f"{BASE}/exports", params={"kind": "popia_register"}, headers=h)).json()
    assert history[0]["id"] == r.headers["x-export-id"]
