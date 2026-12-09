"""Merchant money health (metrics + advice from the business's own numbers; advanced tools locked by plan) and
BukkaPay's own invoices to merchants (fee statements from the ledger, branded PDF, emailed once)."""
import uuid

from httpx import AsyncClient

from app.db.base import get_session_factory
from app.merchants import statements
from app.models.merchant import Merchant
from tests.test_global_payouts import _merchant as _gp_merchant
from tests.test_merchant_money_actions import _staff


async def test_money_health_reports_metrics_and_advice(client: AsyncClient, business_user: dict, funded_user: dict):
    mid = await _gp_merchant(client, business_user, funded_user)  # R300 sale
    r = await client.get(f"/api/merchants/{mid}/money-health", headers=business_user["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    m = body["metrics"]
    assert float(m["sales30"]) >= 300 and m["payments30"] >= 1 and m["currency"] == "ZAR"
    titles = [a["title"] for a in body["advice"]]
    assert "Keep business and personal money apart" in titles and "Cash buffer" in titles
    assert all(a["text"] for a in body["advice"] if not a["locked"])  # nothing locked shows an empty card
    if body["advancedUnlocked"]:
        assert body["forecast"] and len(body["forecast"]["points"]) == 30
    cashier = await _staff(client, business_user, mid, "cashier")
    assert (await client.get(f"/api/merchants/{mid}/money-health", headers=cashier["headers"])).status_code == 403


async def test_bukkapay_fee_statement_pdf_and_send_once(client: AsyncClient, business_user: dict, funded_user: dict):
    mid = await _gp_merchant(client, business_user, funded_user)
    async with get_session_factory()() as db:
        merchant = await db.get(Merchant, uuid.UUID(mid))
        months = await statements.fee_months(db, merchant)
        assert months and months[0]["fees"] > 0  # the merchant fee on the R300 sale
        current = await statements.fee_statements(db, merchant, closed_only=False)
        assert current and current[0].kind == "fees" and current[0].total == months[0]["fees"]
        pdf = statements.render_pdf(merchant, current[0], owner_email="owner@example.com")
        assert pdf.startswith(b"%PDF") and len(pdf) > 1000
        assert await statements._send(db, merchant, current[0]) is True
        assert await statements._send(db, merchant, current[0]) is False  # emailed once only
        await db.commit()
    listed = (await client.get(f"/api/merchants/{mid}/bukkapay-invoices", headers=business_user["headers"])).json()
    assert all(d["kind"] in ("plan", "fees") for d in listed)  # this month is still open: not listed yet
    assert (await client.get(f"/api/merchants/{mid}/bukkapay-invoices/BKP-NOPE/pdf",
                             headers=business_user["headers"])).status_code == 404
    cashier = await _staff(client, business_user, mid, "cashier")
    assert (await client.get(f"/api/merchants/{mid}/bukkapay-invoices", headers=cashier["headers"])).status_code == 403
