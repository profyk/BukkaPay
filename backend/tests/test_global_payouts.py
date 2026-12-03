"""Merchant global payouts on the shared payout engine: quote → (owner approval) → (BukkaPay review) → rail →
confirmed only by the rail; balances, duplicates, rejection refunds and tenant isolation."""
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.base import get_session_factory
from app.models.ledger import LedgerAccount
from app.models.merchant import MerchantStaff
from app.network import outbox
from app.payouts import rails
from mock_providers.scenarios import MockPayoutRail
from tests.conftest import TEST_PIN, signup_business

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _mock_rail():
    rails.MOCK.scenario = "accept"
    rails.MOCK.calls.clear()
    rails.MOCK.by_key.clear()
    yield
    rails.MOCK.scenario = "accept"


async def _sql(stmt: str, **params):
    async with get_session_factory()() as db:
        await db.execute(text(stmt), params)
        await db.commit()


async def _merchant(client, owner, payer) -> str:
    """A verified ZA merchant with ZAR 300 of sales (less the merchant fee) in its balance."""
    r = await client.post("/api/merchants", json={"businessName": "Global Payout Co", "businessType": "retail"},
                          headers=owner["headers"])
    mid = r.json()["id"]
    await _sql("UPDATE merchants SET kyb_status='approved' WHERE id=:id", id=mid)
    paid = await client.post(f"/api/merchant-pay/{mid}", json={"amount": "300.00", "pin": TEST_PIN},
                             headers=payer["headers"])
    assert paid.status_code == 201, paid.text
    await _sql("UPDATE feature_flags SET status='live' WHERE key='merchant.global_payouts'")
    return mid


async def _balance(mid: str, ccy: str = "ZAR") -> Decimal:
    async with get_session_factory()() as db:
        a = (await db.execute(select(LedgerAccount).where(LedgerAccount.code == f"merchant:{mid}:{ccy}"))).scalar_one()
        return a.balance


async def _beneficiary(client, who, mid) -> str:
    r = await client.post(f"/api/merchants/{mid}/global-payouts/beneficiaries", json={
        "country": "ZA", "currency": "ZAR", "method": "bank", "firstName": "Thandi", "lastName": "Mokoena",
        "bankCode": "fnb", "bankName": "FNB", "accountNumber": "62012345678", "branchCode": "250655"},
        headers=who["headers"])
    assert r.status_code == 201, r.text
    assert r.json()["account"] == "•••5678"  # never the full number
    return r.json()["id"]


async def _quote(client, who, mid, bid, amount="100.00"):
    r = await client.post(f"/api/merchants/{mid}/global-payouts/quote", json={
        "beneficiaryId": bid, "sourceCurrency": "ZAR", "amount": amount, "purpose": "supplier_payment"},
        headers=who["headers"])
    assert r.status_code == 201, r.text
    return r.json()


async def test_owner_payout_reaches_completed_only_on_rail_confirmation(client: AsyncClient, business_user: dict,
                                                                         funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    start = await _balance(mid)
    bid = await _beneficiary(client, business_user, mid)
    q = await _quote(client, business_user, mid, bid)
    assert q["statusLabel"] == "Draft"
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "confirmed"  # the owner's own payout goes straight on
    assert await _balance(mid) == start - Decimal(q["total"])

    await outbox.process_due(get_session_factory(), limit=50)
    listed = (await client.get(f"/api/merchants/{mid}/global-payouts", headers=business_user["headers"])).json()
    p = listed["items"][0]
    call = next(c for c in rails.MOCK.calls if c.reference == q["reference"])
    assert p["status"] == "submitted" and p["statusLabel"] == "Submitted to provider"  # not completed yet
    ref = rails.MOCK.by_key[call.idempotency_key].provider_reference
    assert call.sender.full_name == "Global Payout Co"  # the business is the sender
    assert (await MockPayoutRail(client).webhook(ref, "paid")).json()["status"] == "processed"
    p = (await client.get(f"/api/merchants/{mid}/global-payouts", headers=business_user["headers"])).json()["items"][0]
    assert p["status"] == "paid" and p["statusLabel"] == "Completed"


async def test_staff_request_needs_the_owner_and_rejection_moves_nothing(client: AsyncClient, business_user: dict,
                                                                         funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    staff = await signup_business(client, "Finance Person")
    async with get_session_factory()() as db:
        db.add(MerchantStaff(merchant_id=uuid.UUID(mid), invite_code=uuid.uuid4().hex, user_id=uuid.UUID(staff["user"]["id"]),
                             name="Finance Person", role="finance", status="active"))
        await db.commit()
    start = await _balance(mid)
    bid = await _beneficiary(client, staff, mid)
    q = await _quote(client, staff, mid, bid)
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/submit", json={"pin": TEST_PIN},
                          headers=staff["headers"])
    assert r.json()["status"] == "pending_approval"
    assert await _balance(mid) == start  # nothing moved yet
    # Staff can't approve their own request (owner-only route).
    assert (await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/approve", json={"pin": TEST_PIN},
                              headers=staff["headers"])).status_code == 403
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/reject", json={"reason": "Wrong supplier"},
                          headers=business_user["headers"])
    assert r.json()["status"] == "rejected" and await _balance(mid) == start

    q2 = await _quote(client, staff, mid, bid, "50.00")
    await client.post(f"/api/merchants/{mid}/global-payouts/{q2['id']}/submit", json={"pin": TEST_PIN},
                      headers=staff["headers"])
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q2['id']}/approve", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.json()["status"] == "confirmed" and r.json()["approvedAt"], r.text
    assert await _balance(mid) == start - Decimal(r.json()["total"])


async def test_large_payout_waits_for_bukkapay_review(client: AsyncClient, admin: dict, business_user: dict,
                                                      funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    r = await client.put("/api/admin/global-payouts/thresholds", json={"thresholds": {"ZAR": "150.00"}},
                         headers=admin["headers"])
    assert r.status_code == 200 and r.json()["ZAR"] == "150.00"
    start = await _balance(mid)
    bid = await _beneficiary(client, business_user, mid)
    q = await _quote(client, business_user, mid, bid, "200.00")
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.json()["status"] == "under_review"
    await outbox.process_due(get_session_factory(), limit=50)
    assert q["reference"] not in [c.reference for c in rails.MOCK.calls]  # never sent before the review

    listed = (await client.get("/api/admin/global-payouts", params={"status": "under_review"},
                               headers=admin["headers"])).json()
    assert listed["items"][0]["merchant"]["name"] == "Global Payout Co"
    assert (await client.post(f"/api/admin/global-payouts/{q['id']}/review", json={"decision": "reject"},
                              headers=admin["headers"])).status_code == 400  # needs a reason
    r = await client.post(f"/api/admin/global-payouts/{q['id']}/review",
                          json={"decision": "reject", "note": "Beneficiary not matching invoices"},
                          headers=admin["headers"])
    assert r.json()["status"] == "rejected", r.text
    assert await _balance(mid) == start  # the full amount (fee included) went back

    q2 = await _quote(client, business_user, mid, bid, "180.00")
    await client.post(f"/api/merchants/{mid}/global-payouts/{q2['id']}/submit", json={"pin": TEST_PIN},
                      headers=business_user["headers"])
    r = await client.post(f"/api/admin/global-payouts/{q2['id']}/review", json={"decision": "approve"},
                          headers=admin["headers"])
    assert r.json()["status"] == "confirmed"
    await outbox.process_due(get_session_factory(), limit=50)
    assert q2["reference"] in [c.reference for c in rails.MOCK.calls]


async def test_duplicates_insufficient_balance_failure_and_isolation(client: AsyncClient, business_user: dict,
                                                                     other_business_user: dict, funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    bid = await _beneficiary(client, business_user, mid)
    q = await _quote(client, business_user, mid, bid, "40.00")
    await client.post(f"/api/merchants/{mid}/global-payouts/{q['id']}/submit", json={"pin": TEST_PIN},
                      headers=business_user["headers"])
    q2 = await _quote(client, business_user, mid, bid, "40.00")
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q2['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.status_code == 409 and "duplicate" in r.json()["error"]
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q2['id']}/submit",
                          json={"pin": TEST_PIN, "confirmDuplicate": True}, headers=business_user["headers"])
    assert r.json()["status"] == "confirmed"

    q3 = await _quote(client, business_user, mid, bid, "5000.00")
    r = await client.post(f"/api/merchants/{mid}/global-payouts/{q3['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.status_code == 400 and "business balance" in r.json()["error"]

    # A rail refusal returns the money to the business balance.
    await outbox.process_due(get_session_factory(), limit=50)  # earlier payouts go out first
    before = await _balance(mid)
    rails.MOCK.scenario = "reject"
    q4 = await _quote(client, business_user, mid, bid, "10.00")
    await client.post(f"/api/merchants/{mid}/global-payouts/{q4['id']}/submit", json={"pin": TEST_PIN},
                      headers=business_user["headers"])
    await outbox.process_due(get_session_factory(), limit=50)
    assert await _balance(mid) == before
    items = (await client.get(f"/api/merchants/{mid}/global-payouts", params={"status": "reversed"},
                              headers=business_user["headers"])).json()["items"]
    assert items and items[0]["failureReason"]

    # Another business sees nothing of this one; customers can't reach it at all.
    assert (await client.get(f"/api/merchants/{mid}/global-payouts",
                             headers=other_business_user["headers"])).status_code == 403
    assert (await client.get("/api/payouts", headers=funded_user["headers"])).json() == []


async def test_feature_and_kyb_gates(client: AsyncClient, business_user: dict, funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    await _sql("UPDATE feature_flags SET status='coming_soon' WHERE key='merchant.global_payouts'")
    r = await client.post(f"/api/merchants/{mid}/global-payouts/beneficiaries", json={
        "country": "ZA", "currency": "ZAR", "method": "bank", "firstName": "A", "lastName": "B",
        "bankCode": "fnb", "accountNumber": "62012345678", "branchCode": "250655"}, headers=business_user["headers"])
    assert r.status_code == 503
    await _sql("UPDATE feature_flags SET status='live' WHERE key='merchant.global_payouts'")
    await _sql("UPDATE merchants SET kyb_status='pending' WHERE id=:id", id=mid)
    r = await client.post(f"/api/merchants/{mid}/global-payouts/beneficiaries", json={
        "country": "ZA", "currency": "ZAR", "method": "bank", "firstName": "A", "lastName": "B",
        "bankCode": "fnb", "accountNumber": "62012345678", "branchCode": "250655"}, headers=business_user["headers"])
    assert r.status_code == 403


async def test_payout_review_routes_are_dangerous():
    from app.governance.danger import DANGEROUS

    assert ("POST", "/global-payouts/{payout_id}/review") in DANGEROUS
    assert ("PUT", "/global-payouts/thresholds") in DANGEROUS
