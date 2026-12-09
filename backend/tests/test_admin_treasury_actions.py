"""Admin treasury and reconciliation actions over HTTP: confirming a USDC transfer to Rain (books once, finance roles
only), recording a custodian statement balance (validated), and resolving a reconciliation exception (once — the
first decision, its note and who made it are kept)."""
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from httpx import AsyncClient

from app.db.base import get_session_factory
from app.models.cards import TreasuryRebalanceLog
from app.models.platform import Custodian, ReconciliationItem, ReconciliationRun
from tests.test_ledger import assert_ledger_consistent
from tests.test_network import named_admin


async def test_rebalance_is_confirmed_once_by_treasury_roles(client: AsyncClient, admin: dict):
    async with get_session_factory()() as db:
        log = TreasuryRebalanceLog(trigger="manual", status="alert", usd_liabilities=Decimal("1000"),
                                   target_collateral=Decimal("150"), rain_balance=Decimal("50"),
                                   yellowcard_usd_balance=Decimal("500"), collateral_ratio=Decimal("0.3333"),
                                   amount=Decimal("100"), balance_source="ledger")
        db.add(log)
        await db.commit()
        lid = str(log.id)
    url = f"/api/admin/treasury/rebalance/{lid}/complete"
    support = await named_admin(client, admin, "customer_support")
    assert (await client.post(url, json={"reference": "YC-TX-123"}, headers=support["headers"])).status_code == 403
    assert (await client.post(url, json={"reference": "YC-TX-123", "amount": "-5"},
                              headers=admin["headers"])).status_code in (400, 422)
    r = await client.post(url, json={"reference": "YC-TX-123"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    again = await client.post(url, json={"reference": "YC-TX-123"}, headers=admin["headers"])
    assert again.status_code == 409  # booked once only
    assert (await client.post(f"/api/admin/treasury/rebalance/{uuid.uuid4()}/complete", json={"reference": "x123"},
                              headers=admin["headers"])).status_code == 404
    await assert_ledger_consistent()


async def test_custodian_balance_is_validated(client: AsyncClient, admin: dict):
    async with get_session_factory()() as db:
        c = Custodian(name=f"Statement Bank {uuid.uuid4().hex[:5]}", country_code="ZA", institution_type="bank",
                      status="prospect")
        db.add(c)
        await db.commit()
        cid = str(c.id)
    body = {"custodianId": cid, "currency": "ZAR", "asOf": datetime.now(UTC).isoformat(), "source": "statement"}
    for bad in ("-1.00", "12.345", "abc", "NaN"):
        r = await client.post("/api/admin/treasury/custodian-balances", json={**body, "balance": bad},
                              headers=admin["headers"])
        assert r.status_code == 400, (bad, r.text)
    assert (await client.post("/api/admin/treasury/custodian-balances", json={**body, "custodianId": str(uuid.uuid4()),
                                                                             "balance": "1.00"},
                              headers=admin["headers"])).status_code == 404
    r = await client.post("/api/admin/treasury/custodian-balances", json={**body, "balance": "0.00"}, headers=admin["headers"])
    assert r.status_code == 201 and r.json()["balance"] == "0.00", r.text  # zero doesn't skew proof of reserve


async def test_reconciliation_exception_is_resolved_once(client: AsyncClient, admin: dict):
    async with get_session_factory()() as db:
        run = ReconciliationRun(kind="payout_statement", provider="mock", status="completed", summary={}, started_by="test")
        db.add(run)
        await db.flush()
        item = ReconciliationItem(run_id=run.id, result="amount_mismatch", reference="MOCK-1", currency="ZAR",
                                  ledger_amount=Decimal("10"), provider_amount=Decimal("11"))
        db.add(item)
        await db.commit()
        iid = str(item.id)
    url = f"/api/admin/reconciliation/items/{iid}/resolve"
    assert (await client.post(url, json={"resolution": "resolved", "note": "ok"}, headers=admin["headers"])).status_code == 400
    assert (await client.post(url, json={"resolution": "deleted", "note": "Bank confirmed"},
                              headers=admin["headers"])).status_code == 400
    r = await client.post(url, json={"resolution": "resolved", "note": "Bank statement shows R11, fee of R1"},
                          headers=admin["headers"])
    assert r.status_code == 200, r.text
    again = await client.post(url, json={"resolution": "ignored", "note": "Overwriting the first decision"},
                              headers=admin["headers"])
    assert again.status_code == 409  # the first decision stands
    async with get_session_factory()() as db:
        assert (await db.get(ReconciliationItem, uuid.UUID(iid))).resolution_note.startswith("Bank statement")
