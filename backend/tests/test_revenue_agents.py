"""Revenue: the monthly account fee (charge, retry, waivers, never debt),
pricing settings and the revenue report; and the cash agent network
(cash-in, code-based cash-out, expiry/cancel refunds, wrong-code lockout)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import text, update

from app.agents import service as agents
from app.db.base import get_session_factory
from app.ledger import accounts, posting
from app.models.merchant import Merchant
from app.models.platform import FeeSchedule
from app.models.revenue import AgentTransaction
from app.pricing import service as pricing
from tests.conftest import TEST_PIN, fund_card, signup_business
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup
from tests.test_yellowcard import yc_live  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _rule(product: str, **kw) -> uuid.UUID:
    async with get_session_factory()() as db:
        rule = FeeSchedule(product=product, active=True, priority=10, **kw)
        db.add(rule)
        await db.commit()
        return rule.id


async def _retire(rule_id: uuid.UUID) -> None:
    async with get_session_factory()() as db:
        await db.execute(update(FeeSchedule).where(FeeSchedule.id == rule_id).values(active=False))
        await db.commit()


async def _balance(code: str) -> Decimal:
    async with get_session_factory()() as db:
        row = (await db.execute(text("SELECT balance FROM ledger_accounts WHERE code = :c"), {"c": code})).first()
        return row[0] if row else Decimal("0.00")


async def test_customers_have_no_billing_plan(client: AsyncClient):
    """Only merchants have plans: no monthly account fee for customers, even with an old fee rule."""
    from app.workers import settings as worker_settings

    rule = await _rule("account_monthly", country_code="ZA", currency="ZAR", customer_type="personal",
                       fixed=Decimal("25.00"))
    try:
        payer = await signup(client, "ZA", kyc_level=2)
        await fund_card(payer["card_id"], "100.00")
        plan = (await client.get("/api/pricing/my-plan", headers=payer["headers"])).json()
        assert plan["enabled"] is False and plan["monthlyFee"] == "0.00"
        jobs = {getattr(j.coroutine, "__name__", "") for j in worker_settings.WorkerSettings.cron_jobs}
        assert "charge_account_fees" not in jobs
        assert not hasattr(pricing, "charge_account_fees")
        assert await card_balance(payer["card_id"]) == Decimal("100.00")
    finally:
        await _retire(rule)


async def test_admin_pricing_settings_and_simulator(client: AsyncClient, admin: dict):
    r = await client.get("/api/admin/pricing/settings", headers=admin["headers"])
    assert r.status_code == 200 and r.json()["agents"]["cash_out_agent_share_pct"] == 50
    bad = await client.patch("/api/admin/pricing/settings/agents", json={"cash_out_agent_share_pct": 120},
                             headers=admin["headers"])
    assert bad.status_code == 400
    unknown = await client.patch("/api/admin/pricing/settings/agents", json={"nope": 1}, headers=admin["headers"])
    assert unknown.status_code == 400
    r = await client.patch("/api/admin/pricing/settings/agents", json={"code_ttl_minutes": 45},
                           headers=admin["headers"])
    assert r.status_code == 200 and r.json()["code_ttl_minutes"] == 45
    await client.patch("/api/admin/pricing/settings/agents", json={"code_ttl_minutes": 30}, headers=admin["headers"])

    rule = await _rule("card_atm_withdrawal", currency="ZAR", country_code="ZA", fixed=Decimal("15.00"))
    r = await client.post("/api/admin/pricing/simulate", json={"product": "card_atm_withdrawal", "amount": "500",
                                                               "currency": "ZAR", "country": "ZA"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["fee"] == "15.00"
    await _retire(rule)
    assert (await client.post("/api/admin/pricing/simulate", json={"product": "bogus", "currency": "ZAR"},
                              headers=admin["headers"])).status_code == 400
    r = await client.get("/api/admin/revenue?days=7", headers=admin["headers"])
    assert r.status_code == 200 and isinstance(r.json()["streams"], list)


# ─── cash agents ────────────────────────────────────────────────────────────


async def _agent(client: AsyncClient, admin: dict, float_amount: str = "1000.00") -> tuple[dict, str, str]:
    owner = await signup_business(client, "Spaza Agent")
    r = await client.post("/api/merchants", json={"businessName": "Mma Spaza", "businessType": "retail"},
                          headers=owner["headers"])
    mid = r.json()["id"]
    # Unverified businesses can't apply.
    r = await client.post(f"/api/merchants/{mid}/agent", json={"displayName": "Mma Spaza",
                                                               "address": "12 Main Rd, Soweto", "city": "Soweto"},
                          headers=owner["headers"])
    assert r.status_code == 403
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE merchants SET kyb_status='approved' WHERE id=:id"), {"id": mid})
        merchant = await db.get(Merchant, uuid.UUID(mid))
        await posting.post(db, kind="test_funding", description="agent float", legs=[
            posting.debit(await accounts.provider_clearing(db, "test", "ZAR"), Decimal(float_amount)),
            posting.credit(await accounts.merchant_account(db, merchant, "ZAR"), Decimal(float_amount))])
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/agent", json={"displayName": "Mma Spaza",
                                                               "address": "12 Main Rd, Soweto", "city": "Soweto"},
                          headers=owner["headers"])
    assert r.status_code == 201 and r.json()["status"] == "pending"
    agent_id = r.json()["id"]
    # Not active yet: can't serve customers.
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": "x" * 8, "amount": "10",
                                                                       "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code in (403, 404)
    r = await client.patch(f"/api/admin/agents/{agent_id}", json={"status": "active"}, headers=admin["headers"])
    assert r.status_code == 200, r.text
    return owner, mid, agent_id


async def _code(client, user, amount="100.00"):
    r = await client.post("/api/agents/cash-out", json={"walletId": user["card_id"], "amount": amount, "pin": TEST_PIN},
                          headers=user["headers"])
    assert r.status_code == 201, r.text
    return r.json()


async def test_agent_cash_in_and_cash_out(client: AsyncClient, admin: dict):
    """R10 on each cash-in / cash-out, half to the agent, half to BukkaPay."""
    owner, mid, agent_id = await _agent(client, admin)
    rules = [await _rule("cash_in", country_code="ZA", currency="ZAR", fixed=Decimal("10.00")),
             await _rule("cash_out", country_code="ZA", currency="ZAR", fixed=Decimal("10.00"))]
    try:
        customer = await signup(client, "ZA", kyc_level=1)
        agents_list = (await client.get("/api/agents?city=Soweto", headers=customer["headers"])).json()
        assert any(a["id"] == agent_id and a["agentType"] == "sme" for a in agents_list)
        fees_before = await _balance("revenue:agent_fees:ZAR")

        # Cash-in: the customer hands over R210 for R200; the agent keeps R5, BukkaPay's R5 comes off the float.
        q = (await client.get(f"/api/merchants/{mid}/agent/cash-in/quote", params={"amount": "200"},
                              headers=owner["headers"])).json()
        assert (q["fee"], q["customerPays"], q["agentEarns"], q["floatNeeded"]) == ("10.00", "210.00", "5.00", "205.00")
        cq = (await client.get("/api/agents/cash-in/quote", params={"amount": "200"}, headers=customer["headers"])).json()
        assert cq["handOver"] == "210.00"
        username = customer["user"]["username"]
        r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": username, "amount": "200.00",
                                                                           "pin": TEST_PIN}, headers=owner["headers"])
        assert r.status_code == 201, r.text
        assert r.json()["commission"] == "5.00" and r.json()["fee"] == "10.00"
        assert await card_balance(customer["card_id"]) == Decimal("200.00")
        assert await _balance(f"merchant:{mid}:ZAR") == Decimal("795.00")  # 1000 - 200 - our R5
        # Not enough float.
        r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": username, "amount": "5000.00",
                                                                           "pin": TEST_PIN}, headers=owner["headers"])
        assert r.status_code in (402, 409)

        # Cash-out: R110 held for R100 cash; the agent gets R100 + R5 back on its float.
        q = (await client.get(f"/api/agents/cash-out/quote?walletId={customer['card_id']}&amount=100",
                              headers=customer["headers"])).json()
        assert q["fee"] == "10.00" and q["total"] == "110.00"
        issued = await _code(client, customer)
        assert len(issued["code"]) == 8
        assert await card_balance(customer["card_id"]) == Decimal("90.00")
        wrong = "00000000" if issued["code"] != "00000000" else "11111111"
        r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": wrong}, headers=owner["headers"])
        assert r.status_code == 404
        r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": issued["code"]},
                              headers=owner["headers"])
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "completed" and r.json()["commission"] == "5.00"
        assert await _balance(f"merchant:{mid}:ZAR") == Decimal("900.00")  # 795 + 100 + 5
        assert await _balance("revenue:agent_fees:ZAR") == fees_before + Decimal("10.00")  # R5 + R5
        r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": issued["code"]},
                              headers=owner["headers"])
        assert r.status_code == 404  # single use

        me = (await client.get(f"/api/merchants/{mid}/agent", headers=owner["headers"])).json()
        assert me["earnings"]["todayTotal"] == "10.00" and me["earnings"]["today"]["cash_in"]["count"] == 1
        history = (await client.get("/api/agents/transactions", headers=customer["headers"])).json()
        assert {t["kind"] for t in history} == {"cash_in", "cash_out"} and "code" not in history[0]
        await assert_ledger_consistent()
    finally:
        for rid in rules:
            await _retire(rid)


async def test_only_registered_businesses_can_be_agents(client: AsyncClient, admin: dict):
    types = {t["value"] for t in (await client.get("/api/public/agent-types")).json()}
    assert types == {"sme", "business", "supermarket", "money_market"}
    owner = await signup_business(client, "Fresh Supermarket")
    mid = (await client.post("/api/merchants", json={"businessName": "Fresh Supermarket", "businessType": "retail"},
                             headers=owner["headers"])).json()["id"]
    body = {"displayName": "Fresh Supermarket", "agentType": "supermarket", "address": "3 Long St, Cape Town",
            "city": "Cape Town"}
    # An individual seller (ID only, no company registration) can't be an agent.
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE merchants SET kyb_status='approved', verification_tier='individual' WHERE id=:id"),
                         {"id": mid})
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/agent", json=body, headers=owner["headers"])
    assert r.status_code == 403 and "registered businesses" in r.json()["error"]
    # A registered business may apply while its verification is reviewed, but is activated only once approved.
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE merchants SET kyb_status='pending', verification_tier='business' WHERE id=:id"),
                         {"id": mid})
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/agent", json=body, headers=owner["headers"])
    assert r.status_code == 201 and r.json()["agentType"] == "supermarket" and r.json()["status"] == "pending"
    r = await client.patch(f"/api/admin/agents/{r.json()['id']}", json={"status": "active"}, headers=admin["headers"])
    assert r.status_code == 409
    r = await client.post(f"/api/merchants/{mid}/agent", json={**body, "agentType": "spaza_shop"},
                          headers=owner["headers"])
    assert r.status_code == 400


async def test_agent_tops_up_float_by_bank_deposit(client: AsyncClient, admin: dict, yc_live):  # noqa: F811
    owner, mid, _ = await _agent(client, admin, float_amount="0.01")
    r = await client.post(f"/api/merchants/{mid}/float/topup", json={"amount": "500.00"}, headers=owner["headers"])
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    assert ref.startswith("MTU-")
    r = await client.post("/api/dev/yellowcard/simulate", json={"reference": ref, "status": "complete"},
                          headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert await _balance(f"merchant:{mid}:ZAR") == Decimal("500.01")
    await assert_ledger_consistent()


async def test_cash_out_cancel_expire_and_lockout(client: AsyncClient, admin: dict):
    owner, mid, agent_id = await _agent(client, admin)
    customer = await signup(client, "ZA", kyc_level=1)
    await fund_card(customer["card_id"], "500.00")
    unverified = await signup(client, "ZA", kyc_level=0)
    await fund_card(unverified["card_id"], "50.00")
    r = await client.post("/api/agents/cash-out", json={"walletId": unverified["card_id"], "amount": "10",
                                                        "pin": TEST_PIN}, headers=unverified["headers"])
    assert r.status_code == 403

    # Cancel: money back.
    issued = await _code(client, customer)
    r = await client.post(f"/api/agents/cash-out/{issued['id']}/cancel", headers=customer["headers"])
    assert r.json()["status"] == "cancelled"
    assert await card_balance(customer["card_id"]) == Decimal("500.00")
    r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": issued["code"]},
                          headers=owner["headers"])
    assert r.status_code == 404

    # Expire: the job returns the money.
    issued = await _code(client, customer)
    async with get_session_factory()() as db:
        await db.execute(update(AgentTransaction).where(AgentTransaction.id == uuid.UUID(issued["id"]))
                         .values(expires_at=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": issued["code"]},
                          headers=owner["headers"])
    assert r.status_code == 410
    async with get_session_factory()() as db:
        assert await agents.expire_codes(db) >= 1
        await db.commit()
    assert await card_balance(customer["card_id"]) == Decimal("500.00")

    # Too many wrong codes lock the agent out, even for a right code.
    from app.core.redis import get_redis

    await get_redis().delete(f"agent:wrong_codes:{agent_id}")
    issued = await _code(client, customer)
    wrong = "00000000" if issued["code"] != "00000000" else "11111111"
    for _ in range(5):
        r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": wrong}, headers=owner["headers"])
        assert r.status_code == 404
    r = await client.post(f"/api/merchants/{mid}/agent/cash-out", json={"code": issued["code"]},
                          headers=owner["headers"])
    assert r.status_code == 429

    # The hold account equals the open codes (reconciliation check).
    async with get_session_factory()() as db:
        pending = (await db.execute(text(
            "SELECT COALESCE(sum(amount + fee), 0) FROM agent_transactions "
            "WHERE kind='cash_out' AND status='pending' AND currency='ZAR'"))).scalar_one()
    assert await _balance("agent:cashout_hold:ZAR") == pending
    await assert_ledger_consistent()


async def test_cash_out_only_in_a_currency_agents_pay(client: AsyncClient, admin: dict):
    """A USD code in South Africa could never be collected: refuse it and point to moving money first."""
    await _agent(client, admin)
    u = await signup(client, "ZA", kyc_level=2)
    usd = next(c for c in (await client.get("/api/cards", headers=u["headers"])).json() if c["currency"] == "USD")
    await fund_card(usd["id"], "50.00")
    r = await client.get("/api/agents/cash-out/quote", params={"walletId": usd["id"], "amount": "10"},
                         headers=u["headers"])
    assert r.status_code == 409 and "ZAR" in r.json()["error"]
    r = await client.post("/api/agents/cash-out", json={"walletId": usd["id"], "amount": "10", "pin": TEST_PIN},
                          headers=u["headers"])
    assert r.status_code == 409


async def test_cash_aml_controls(client: AsyncClient, admin: dict):
    """Self-dealing blocked, daily cash limit by KYC level, aggregated cash over the FIC threshold flagged (possible
    STR), open case pauses cash. (Single-transaction CTRs: tests/test_regulatory.py.)"""
    from sqlalchemy import select

    from app.models.platform import ComplianceCase, RiskEvent

    owner, mid, agent_id = await _agent(client, admin, float_amount="200000.00")
    r = await client.patch(f"/api/admin/agents/{agent_id}", json={"dailyLimit": "100000"}, headers=admin["headers"])
    assert r.status_code == 200, r.text
    # Self-dealing: the agent owner's own personal account (same phone) can't be served.
    me = await signup(client, "ZA", kyc_level=2)
    async with get_session_factory()() as db:
        for uid in (owner["user"]["id"], me["user"]["id"]):
            await db.execute(text("UPDATE users SET phone='+27831112222' WHERE id=:i"), {"i": uuid.UUID(uid)})
        await db.commit()
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": me["user"]["username"],
                          "amount": "100", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 403 and "own accounts" in r.json()["error"]

    # Basic verification (level 1): R3,000 a day in cash.
    basic = await signup(client, "ZA", kyc_level=1)
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": basic["user"]["username"],
                          "amount": "3500", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 409 and "Daily cash limit" in r.json()["error"]

    # Fully verified (level 3): R50,000 a day. Two deposits that only exceed the FIC threshold together are NOT a
    # CTR (FICA s28 is per transaction, FIC Guidance Note 5C) but a possible structuring STR: a high-priority case.
    full = await signup(client, "ZA", kyc_level=3)
    async with get_session_factory()() as db:  # an established customer (not the new-account rule)
        await db.execute(text("UPDATE users SET created_at = now() - interval '90 days' WHERE id=:i"),
                         {"i": uuid.UUID(full["user"]["id"])})
        await db.commit()
    for amount in ("30000", "20000"):
        r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": full["user"]["username"],
                              "amount": amount, "pin": TEST_PIN}, headers=owner["headers"])
        assert r.status_code == 201, r.text
    async with get_session_factory()() as db:
        rules = {e.rule for e in (await db.execute(select(RiskEvent).where(
            RiskEvent.user_id == uuid.UUID(full["user"]["id"])))).scalars()}
        assert "cash_aggregate_over_threshold_cash_in" in rules and "cash_threshold_report_cash_in" not in rules
        case = (await db.execute(select(ComplianceCase).where(
            ComplianceCase.user_id == uuid.UUID(full["user"]["id"]), ComplianceCase.priority == "high"))).scalars().first()
        assert case is not None and case.status == "open"
    # With an open high-priority case, cash is paused for that customer.
    r = await client.post(f"/api/merchants/{mid}/agent/cash-in", json={"customer": full["user"]["username"],
                          "amount": "10", "pin": TEST_PIN}, headers=owner["headers"])
    assert r.status_code == 403 and "review" in r.json()["error"]
    await assert_ledger_consistent()
