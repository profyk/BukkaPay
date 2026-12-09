"""Trade compliance: tiers, pre-approved corporate limits, the trade-payment gate (auto / EDD / documents), escrow,
SARB allowances, the customs tracker, consents, views, guards and the regulator downloads (app.trade_compliance)."""
import io
import uuid
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.models.trade_compliance import ConsentRecord, TradePayment
from tests.conftest import TEST_PIN, fund_card, signup_business
from tests.test_kyc import JPEG
from tests.test_network import signup
from tests.test_payouts import _quote, _recipient, _reset_mock_rail  # noqa: F401
from tests.test_trade import _invoice, _supplier

ADMIN = "/api/admin/compliance"


async def _sql(q: str, **kw) -> None:
    async with get_session_factory()() as db:
        await db.execute(text(q), kw)
        await db.commit()


async def _verified(client: AsyncClient, balance: str = "50000.00") -> dict:
    u = await signup(client, "ZA", kyc_level=2)
    await _sql("UPDATE users SET kyc_status='approved', kyc_full_name='Ayanda Zulu' WHERE id=:i", i=uuid.UUID(u["user"]["id"]))
    if Decimal(balance) > 0:
        await fund_card(u["card_id"], balance)
    return u


async def _doc(client: AsyncClient, u: dict, kind: str, reference: str | None = None, tp: str | None = None) -> str:
    r = await client.post("/api/upload", json={"base64": JPEG, "mimeType": "image/jpeg", "purpose": "trade"},
                          headers=u["headers"])
    assert r.status_code == 200 and r.json()["documentId"], r.text
    doc_id = r.json()["documentId"]
    r = await client.post(f"/api/trade-documents/{doc_id}", json={"kind": kind, "reference": reference,
                                                                  "tradePaymentId": tp}, headers=u["headers"])
    assert r.status_code == 200, r.text
    return doc_id


async def _pay_invoice(client, u, inv, *, settlement="instant", docs=(), merchant_id=None):
    return await client.post("/api/trade-payments", json={
        "kind": "domestic", "settlement": settlement, "tradeInvoiceReference": inv["reference"], "fromCardId": u["card_id"],
        "documentIds": list(docs), "payerMerchantId": merchant_id, "pin": TEST_PIN}, headers=u["headers"])


# ─── tiers and consents ────────────────────────────────────────────────────


async def test_signup_records_consents_and_tiers_follow_evidence(client: AsyncClient, admin: dict):
    u = await signup(client, "ZA")
    async with get_session_factory()() as db:
        kinds = {c.kind for c in (await db.execute(select(ConsentRecord).where(
            ConsentRecord.user_id == uuid.UUID(u["user"]["id"])))).scalars()}
    assert {"terms", "privacy_policy"} <= kinds
    assert (await client.get("/api/compliance/profile", headers=u["headers"])).json()["tier"] == 0

    await _sql("UPDATE users SET kyc_status='approved' WHERE id=:i", i=uuid.UUID(u["user"]["id"]))
    prof = (await client.get("/api/compliance/profile", headers=u["headers"])).json()
    assert prof["tier"] == 1 and any("face scan" in n for n in prof["nextTierNeeds"])
    proof = await _doc(client, u, "proof_of_address")
    await client.post("/api/compliance/profile/address", json={"address": "12 Long Street, Cape Town 8001",
                      "documentId": proof}, headers=u["headers"])
    await client.post("/api/compliance/profile/source-of-funds", json={"description": "Salary from employer"},
                      headers=u["headers"])
    rid = prof["id"]
    r = await client.patch(f"{ADMIN}/subjects/{rid}", json={"verifyAddress": True, "verifySourceOfFunds": True},
                           headers=admin["headers"])
    assert r.status_code == 200 and r.json()["tier"] == 1  # still no liveness check
    await _sql("INSERT INTO kyc_submissions (user_id, method, status, consent_version, consent_at) "
               "VALUES (:u, 'smileid', 'approved', 'test', now())", u=uuid.UUID(u["user"]["id"]))
    assert (await client.get("/api/compliance/profile", headers=u["headers"])).json()["tier"] == 2
    # Pre-approved limits are for Tier 3 businesses only.
    r = await client.patch(f"{ADMIN}/subjects/{rid}", json={"preApprovedTradeLimitZar": "100000"}, headers=admin["headers"])
    assert r.status_code == 409


# ─── domestic trade payments ───────────────────────────────────────────────


async def test_small_trade_payment_on_a_bukkapay_invoice_pays_automatically(client: AsyncClient):
    """The BukkaPay-issued trade invoice is the invoice document: nothing to upload for a routine payment."""
    owner, mid = await _supplier(client)
    buyer = await _verified(client)
    inv = await _invoice(client, owner, mid, qty="10", price="45.50")
    r = await _pay_invoice(client, buyer, inv)
    assert r.status_code == 201, r.text
    tp = r.json()["id"]
    body = (await client.get(f"/api/trade-payments/{tp}", headers=buyer["headers"])).json()
    assert body["status"] == "completed" and body["route"] == "auto" and body["invoiceRef"] == inv["reference"], body
    assert [e["event"] for e in body["events"]][-2:] == ["auto_approved", "executed"]
    async with get_session_factory()() as db:
        row = await db.get(TradePayment, uuid.UUID(tp))
        assert row.journal_entry_id is not None


async def test_tier1_over_its_limit_goes_to_edd_and_the_review_is_permanent(client: AsyncClient, admin: dict):
    owner, mid = await _supplier(client)
    buyer = await _verified(client)
    inv = await _invoice(client, owner, mid, qty="100", price="60.00")  # R6,000 > R5,000/day Tier 1
    invoice_doc = await _doc(client, buyer, "commercial_invoice", "INV-6000")
    r = await _pay_invoice(client, buyer, inv, docs=[invoice_doc])
    tp = r.json()["id"]
    assert r.json()["status"] == "pending_documents" and "source_of_funds" in r.json()["requiredDocuments"], r.text
    await _doc(client, buyer, "source_of_funds", None, tp)
    body = (await client.get(f"/api/trade-payments/{tp}", headers=buyer["headers"])).json()
    assert body["status"] == "pending_edd_review" and any("Tier 1" in x for x in body["routeReasons"]), body
    queue = (await client.get(f"{ADMIN}/trade-payments", params={"status": "pending_edd_review"},
                              headers=admin["headers"])).json()
    assert any(x["id"] == tp for x in queue)
    assert (await client.post(f"{ADMIN}/trade-payments/{tp}/decision", json={"decision": "approve", "note": "ok"},
                              headers=admin["headers"])).status_code == 400  # reasons required
    r = await client.post(f"{ADMIN}/trade-payments/{tp}/decision", json={"decision": "approve",
                          "note": "Payslips and supplier confirmed; one-off stock purchase."}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    assert r.json()["reviewedBy"] and any(e["event"] == "edd_approved" and e["details"]["documents"] for e in r.json()["events"])
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("UPDATE trade_payments SET review_note='changed' WHERE id=:i"), {"i": uuid.UUID(tp)})
            await db.commit()
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError):
            await db.execute(text("DELETE FROM trade_payment_events WHERE trade_payment_id=:i"), {"i": uuid.UUID(tp)})
            await db.commit()


async def _tier3_business(client: AsyncClient, admin: dict) -> tuple[dict, str, str]:
    owner = await signup_business(client, "Durban Importers")
    await _sql("UPDATE users SET kyc_status='approved', kyc_level=2 WHERE id=:i", i=uuid.UUID(owner["user"]["id"]))
    r = await client.post("/api/merchants", json={"businessName": "Durban Importers", "businessType": "retail"},
                          headers=owner["headers"])
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    from app.models.wallet import WalletCard

    async with get_session_factory()() as db:
        owner["card_id"] = str((await db.execute(select(WalletCard.id).where(
            WalletCard.user_id == uuid.UUID(owner["user"]["id"])))).scalars().first())
    await _sql("UPDATE merchants SET kyb_status='approved' WHERE id=:id", id=mid)
    bank = await _doc(client, owner, "bank_proof")
    await client.post(f"/api/merchants/{mid}/compliance", json={"cipcRegistrationNumber": "2019/123456/07",
                      "sarsTaxNumber": "9012345678", "sarsCustomsCode": "21234567", "bankProofDocumentId": bank},
                      headers=owner["headers"])
    small = await client.post(f"/api/merchants/{mid}/beneficial-owners", json={"fullName": "Minor Holder",
                              "idNumber": "8001015009087", "ownershipPercent": "2"}, headers=owner["headers"])
    assert small.status_code == 400  # below the beneficial-ownership threshold
    bo = (await client.post(f"/api/merchants/{mid}/beneficial-owners", json={"fullName": "Ayanda Zulu",
                            "idNumber": "8001015009087", "ownershipPercent": "60", "isDirector": True},
                            headers=owner["headers"])).json()
    await client.post(f"{ADMIN}/beneficial-owners/{bo['id']}/verify", json={"screeningStatus": "clear", "verified": True},
                      headers=admin["headers"])
    prof = (await client.get(f"/api/merchants/{mid}/compliance", headers=owner["headers"])).json()
    await client.patch(f"{ADMIN}/subjects/{prof['id']}", json={"verifyCipc": True}, headers=admin["headers"])
    prof = (await client.get(f"/api/merchants/{mid}/compliance", headers=owner["headers"])).json()
    assert prof["tier"] == 3, prof["nextTierNeeds"]
    r = await client.patch(f"{ADMIN}/subjects/{prof['id']}", json={"preApprovedTradeLimitZar": "5000000",
                           "monthlyTradeLimitZar": "20000000"}, headers=admin["headers"])
    assert r.status_code == 200, r.text
    await fund_card(owner["card_id"], "8000000.00")
    return owner, mid, prof["id"]


async def test_tier3_repeat_trades_within_pre_approved_limits_are_instant(client: AsyncClient, admin: dict):
    owner, mid, _rid = await _tier3_business(client, admin)
    sup_owner, sup = await _supplier(client)
    big = await _invoice(client, sup_owner, sup, qty="1000", price="1500.00")  # R1.5m
    # First R1m+ trade (and first to this supplier): source of funds, then the officer.
    r = await _pay_invoice(client, owner, big, docs=[await _doc(client, owner, "proforma_invoice", "PF-1")],
                           merchant_id=mid)
    tp1 = r.json()["id"]
    assert r.json()["status"] == "pending_documents" and "source_of_funds" in r.json()["requiredDocuments"]
    await _doc(client, owner, "source_of_funds", None, tp1)
    body = (await client.get(f"/api/trade-payments/{tp1}", headers=owner["headers"])).json()
    assert body["status"] == "pending_edd_review"
    r = await client.post(f"{ADMIN}/trade-payments/{tp1}/decision", json={"decision": "approve",
                          "note": "KYB current; supplier verified; funds from trading account."}, headers=admin["headers"])
    assert r.json()["status"] == "completed", r.text
    # Repeat trade to the same supplier, within the limits: invoice only, instant.
    again = await _invoice(client, sup_owner, sup, qty="1000", price="1200.00")
    r = await _pay_invoice(client, owner, again, docs=[await _doc(client, owner, "commercial_invoice", "INV-2")],
                           merchant_id=mid)
    assert r.json()["status"] == "completed" and r.json()["route"] == "auto", r.json()
    # Above the per-trade limit: never blocked, routed to review (with source of funds).
    huge = await _invoice(client, sup_owner, sup, qty="1000", price="6000.00")  # R6m
    r = await _pay_invoice(client, owner, huge, docs=[await _doc(client, owner, "commercial_invoice", "INV-3")],
                           merchant_id=mid)
    assert r.json()["status"] == "pending_documents" and any("pre-approved" in x for x in r.json()["routeReasons"])


async def test_escrow_trade_payment_is_held_then_released(client: AsyncClient):
    owner, mid = await _supplier(client)
    buyer = await _verified(client)
    inv = await _invoice(client, owner, mid, mode="escrow", qty="10", price="100.00")
    r = await _pay_invoice(client, buyer, inv, settlement="escrow",
                           docs=[await _doc(client, buyer, "commercial_invoice", "E-1")])
    assert r.json()["status"] == "held_in_escrow" and r.json()["escrowStatus"] == "HELD_IN_ESCROW", r.text
    escrow_ref = r.json()["beneficiary"]["escrow"]
    from app.trade import service as trade

    async with get_session_factory()() as db:
        contract = await trade.get_contract(db, escrow_ref, lock=True)
        await trade.release(db, contract, actor_type="buyer", actor_id=buyer["user"]["id"], event="released")
        await db.commit()
    body = (await client.get(f"/api/trade-payments/{r.json()['id']}", headers=buyer["headers"])).json()
    assert body["status"] == "released_on_milestone" and body["escrowStatus"] == "RELEASED_ON_MILESTONE"


# ─── cross-border: allowances, BoP codes, customs tracker ──────────────────


async def _tier2(client: AsyncClient, admin: dict) -> dict:
    u = await _verified(client, balance="20000.00")
    prof = (await client.get("/api/compliance/profile", headers=u["headers"])).json()
    await _sql("UPDATE kyc_kyb_records SET residential_address_enc='x', address_verified_at=now(), source_of_funds='Salary', "
               "source_of_funds_verified_at=now() WHERE id=:i", i=uuid.UUID(prof["id"]))
    await _sql("INSERT INTO kyc_submissions (user_id, method, status, consent_version, consent_at) "
               "VALUES (:u, 'smileid', 'approved', 'test', now())", u=uuid.UUID(u["user"]["id"]))
    assert (await client.get("/api/compliance/profile", headers=u["headers"])).json()["tier"] == 2
    return u


async def test_cross_border_advance_import_tracks_customs_documents(client: AsyncClient, admin: dict):
    await client.put(f"{ADMIN}/bop-codes", json={"code": "T101", "description": "Advance payment — test",
                     "advanceImport": True, "verified": True}, headers=admin["headers"])
    await client.put(f"{ADMIN}/bop-codes", json={"code": "T999", "description": "Unverified — test"}, headers=admin["headers"])
    u = await _tier2(client, admin)
    rec = await _recipient(client, u)
    quote = await _quote(client, u, rec["id"], amount=50_000)  # R500
    r = await client.post("/api/trade-payments", json={"kind": "cross_border", "payoutId": quote["id"], "bopCode": "T999",
                          "fromCardId": u["card_id"], "pin": TEST_PIN}, headers=u["headers"])
    assert r.status_code == 400  # an unverified BoP category can't be used
    r = await client.post("/api/trade-payments", json={"kind": "cross_border", "payoutId": quote["id"], "bopCode": "T101",
                          "fromCardId": u["card_id"], "pin": TEST_PIN,
                          "documentIds": [await _doc(client, u, "proforma_invoice", "PF-9")]}, headers=u["headers"])
    assert r.status_code == 201 and r.json()["status"] == "completed", r.text
    assert r.json()["allowance"] == "sda" and r.json()["customsStatus"] == "awaiting"
    tp = r.json()["id"]
    awaited = [d for d in r.json()["documents"] if d["status"] == "awaiting"]
    assert {d["kind"] for d in awaited} == {"bill_of_lading", "sars_sad500"}
    prof = (await client.get("/api/compliance/profile", headers=u["headers"])).json()
    assert Decimal(prof["annualSdaUsedZar"]) == Decimal("500.00")
    # Overdue: reminders stop, the payment is flagged and the FIC register gets an alert.
    from app.trade_compliance import customs

    async with get_session_factory()() as db:
        done = await customs.run(db, now=datetime.now(UTC) + timedelta(days=get_settings().customs_docs_due_days + 1))
    assert done["overdue"] >= 2
    body = (await client.get(f"/api/trade-payments/{tp}", headers=u["headers"])).json()
    assert body["customsStatus"] == "overdue"
    alerts = (await client.get(f"{ADMIN}/aml-alerts", params={"status": "active"}, headers=admin["headers"])).json()
    assert any(a["rule"] == "customs_docs_overdue" and a["userId"] == u["user"]["id"] for a in alerts["alerts"])
    # Uploading the documents clears the tracker.
    await _doc(client, u, "airway_bill", "AWB-1", tp)
    await _doc(client, u, "sars_sad500", "SAD-1", tp)
    assert (await client.get(f"/api/trade-payments/{tp}", headers=u["headers"])).json()["customsStatus"] == "received"


async def test_sda_exceeded_goes_to_review_and_tier1_cannot_pay_abroad(client: AsyncClient, admin: dict, monkeypatch):
    t1 = await _verified(client)
    rec1 = await _recipient(client, t1)
    q1 = await _quote(client, t1, rec1["id"], amount=10_000)
    r = await client.post("/api/trade-payments", json={"kind": "cross_border", "payoutId": q1["id"], "bopCode": "T101",
                          "fromCardId": t1["card_id"], "pin": TEST_PIN}, headers=t1["headers"])
    assert r.status_code == 403 and "Tier 2" in r.json()["error"]

    monkeypatch.setattr(get_settings(), "sarb_sda_zar", Decimal("100"))
    await client.put(f"{ADMIN}/bop-codes", json={"code": "T101", "description": "Advance payment — test",
                     "advanceImport": True, "verified": True}, headers=admin["headers"])
    u = await _tier2(client, admin)
    rec = await _recipient(client, u)
    q = await _quote(client, u, rec["id"], amount=50_000)
    r = await client.post("/api/trade-payments", json={"kind": "cross_border", "payoutId": q["id"], "bopCode": "T101",
                          "fromCardId": u["card_id"], "pin": TEST_PIN,
                          "documentIds": [await _doc(client, u, "commercial_invoice", "I-1"),
                                          await _doc(client, u, "source_of_funds")]}, headers=u["headers"])
    assert r.json()["status"] == "pending_edd_review", r.json()
    assert any("Tax Compliance Status PIN" in x for x in r.json()["routeReasons"])


# ─── views, guards, downloads ──────────────────────────────────────────────


async def test_views_guards_and_regulator_downloads(client: AsyncClient, admin: dict):
    owner, mid = await _supplier(client)
    buyer = await _verified(client)
    inv = await _invoice(client, owner, mid)
    r = await _pay_invoice(client, buyer, inv, docs=[await _doc(client, buyer, "commercial_invoice", "INV-V")])
    tp = r.json()["id"]
    async with get_session_factory()() as db:
        row = (await db.execute(text("SELECT tx_type, invoice_ref, aml_flag_status FROM ledger_transactions "
                                     "WHERE trade_reference = :r"), {"r": r.json()["reference"]})).one()
        assert row == ("trade_domestic", "INV-V", "clear")
        assert (await db.execute(text("SELECT count(*) FROM popia_compliance_logs WHERE log_type='consent'"))).scalar() > 0
        assert (await db.execute(text("SELECT count(*) FROM aml_alerts_register"))).scalar() is not None
    for sql in ("DELETE FROM trade_payments WHERE id=:i", "DELETE FROM trade_documents WHERE trade_payment_id=:i"):
        async with get_session_factory()() as db:
            with pytest.raises(DBAPIError):
                await db.execute(text(sql), {"i": uuid.UUID(tp)})
                await db.commit()

    h = admin["headers"]
    today = date.today()
    r = await client.post(f"{ADMIN}/exports/audit-bundle", json={"periodStart": str(today - timedelta(days=2)),
                          "periodEnd": str(today), "riskRating": "medium"}, headers=h)
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        names = set(z.namelist())
        log = z.read("cross_border_trade_bop_log.csv").decode()
    assert names == {"kyc_kyb_cdd_register.csv", "beneficial_ownership_register.csv", "cross_border_trade_bop_log.csv",
                     "internal_ledger_reconciliation.csv", "aml_str_ctr_register.csv",
                     "compliance_attestation_summary.pdf", "SHA256SUMS.txt"}
    assert "INV-V" in log
    ok = await client.post(f"{ADMIN}/exports/{r.headers['x-export-id']}/sign-off",
                           json={"name": "Lerato Mokoena", "manifestSha256": r.headers["x-manifest-sha256"]}, headers=h)
    assert ok.status_code == 200, ok.text
    rmcp = await client.post(f"{ADMIN}/exports/rmcp", headers=h)
    assert rmcp.status_code == 200 and rmcp.content.startswith(b"%PDF")
    assert rmcp.headers["content-disposition"].endswith(f'{datetime.now(UTC):%Y%m%d}_RMCP.pdf"')
    pack = await client.post(f"{ADMIN}/exports/popia-paia-pack", headers=h)
    assert pack.status_code == 200 and pack.content.startswith(b"%PDF") and len(pack.content) > 5000


async def test_old_pay_route_cannot_bypass_compliance(client: AsyncClient):
    """Over the buyer's limits a supplier payment waits for compliance — nothing leaves the wallet."""
    owner, mid = await _supplier(client)
    buyer = await _verified(client)
    await _sql("UPDATE users SET kyc_level=1 WHERE id=:i", i=uuid.UUID(buyer["user"]["id"]))
    cards = (await client.get("/api/cards", headers=buyer["headers"])).json()
    before = next(c for c in cards if c["id"] == buyer["card_id"])["balance"]
    inv = await _invoice(client, owner, mid, qty="1", price="40000")
    r = await _pay_invoice(client, buyer, inv)
    assert r.status_code == 201, r.text
    assert r.json()["status"] in ("pending_documents", "pending_edd_review") and r.json()["receipt"] is None
    cards = (await client.get("/api/cards", headers=buyer["headers"])).json()
    assert next(c for c in cards if c["id"] == buyer["card_id"])["balance"] == before
    mine = (await client.get("/api/trade-payments", headers=buyer["headers"])).json()
    assert any(t["invoiceRef"] == inv["reference"] for t in mine)
