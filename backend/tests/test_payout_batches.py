"""Bulk payouts (payout batches): CSV upload with per-row validation, duplicate rows, maker-checker, funds check,
each valid row paid as an ordinary merchant payout (ledger hold → rail → paid only on the rail's confirmation),
failed rows moving no money, big batches in the worker, idempotent execution and tenant isolation."""
import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.db.base import get_session_factory
from app.models.merchant import MerchantStaff
from app.models.payouts import Payout, PayoutBatchItem
from app.network import outbox
from app.payouts import batches, rails
from mock_providers.scenarios import MockPayoutRail
from tests.conftest import TEST_PIN, signup_business
from tests.test_global_payouts import _balance, _merchant
from tests.test_ledger import assert_ledger_consistent

pytestmark = pytest.mark.asyncio

HEADER = "first_name,last_name,country,method,account_number,bank_code,bank_name,branch_code,msisdn,operator,amount,purpose,reference\n"


def row(first, last, account, amount, *, country="ZA", method="bank", ref=""):
    return f"{first},{last},{country},{method},{account},fnb,FNB,250655,,,{amount},salary,{ref}\n"


async def _drain():
    """Run every due outbox job (payout.execute, payout_batch.execute…) until none are left."""
    for _ in range(50):
        if not await outbox.process_due(get_session_factory(), limit=100, time_budget_seconds=60):
            return


@pytest.fixture(autouse=True)
async def _mock_rail():
    await _drain()  # nothing queued by earlier tests runs during these
    rails.MOCK.scenario = "accept"
    rails.MOCK.calls.clear()
    rails.MOCK.by_key.clear()
    yield
    await _drain()  # and nothing queued here leaks into later tests
    rails.MOCK.calls.clear()
    rails.MOCK.by_key.clear()


async def _upload(client, who, mid, csv_text, name="March salaries"):
    return await client.post(f"/api/merchants/{mid}/payout-batches",
                             json={"name": name, "sourceCurrency": "ZAR", "csv": csv_text}, headers=who["headers"])


async def _detail(client, who, mid, bid):
    return (await client.get(f"/api/merchants/{mid}/payout-batches/{bid}", headers=who["headers"])).json()


async def test_upload_validates_every_row_then_pays_the_valid_ones(client: AsyncClient, business_user: dict,
                                                                   funded_user: dict):
    owner = business_user
    mid = await _merchant(client, owner, funded_user)
    start = await _balance(mid)
    csv_text = (HEADER + row("Thandi", "Mokoena", "62012345678", "20.00", ref="EMP-1")
                + row("Sipho", "Dube", "62098765432", "25.00", ref="EMP-2")
                + row("Bad", "Account", "12", "10.00")                      # account too short
                + row("Thandi", "Mokoena", "62012345678", "20.00"))         # duplicate of line 1
    r = await _upload(client, owner, mid, csv_text)
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["status"] == "draft" and b["itemCount"] == 4 and b["validCount"] == 2 and b["totalSend"] == "45.00"
    errors = {i["line"]: i["error"] for i in b["items"] if i["status"] == "invalid"}
    assert set(errors) == {3, 4} and "line 1" in errors[4]
    assert all(i["account"].startswith("•••") for i in b["items"] if i["account"])  # never full account numbers
    assert await _balance(mid) == start  # nothing moves on upload

    # Invalid rows must be acknowledged; PIN required.
    url = f"/api/merchants/{mid}/payout-batches/{b['id']}/submit"
    assert (await client.post(url, json={"pin": TEST_PIN}, headers=owner["headers"])).status_code == 409
    assert (await client.post(url, json={"pin": "000000", "skipInvalid": True}, headers=owner["headers"])).status_code in (400, 401, 403)
    r = await client.post(url, json={"pin": TEST_PIN, "skipInvalid": True}, headers=owner["headers"])
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["status"] == "completed" and b["counts"]["created"] == 2 and b["counts"]["invalid"] == 2
    spent = start - await _balance(mid)
    assert spent == Decimal("45.00") + Decimal(b["totalFee"])  # rows + fees held, nothing for invalid rows

    # Each row is a normal merchant payout: to the rail via the worker, paid only on the rail's confirmation.
    await _drain()
    d = await _detail(client, owner, mid, b["id"])
    created = [i for i in d["items"] if i["status"] == "created"]
    assert {i["payout"]["status"] for i in created} == {"submitted"}
    for i in created:
        call = next(c for c in rails.MOCK.calls if c.reference == i["payout"]["reference"])
        ref = rails.MOCK.by_key[call.idempotency_key].provider_reference
        assert (await MockPayoutRail(client).webhook(ref, "paid")).json()["status"] == "processed"
    d = await _detail(client, owner, mid, b["id"])
    assert {i["payout"]["statusLabel"] for i in d["items"] if i["payout"]} == {"Completed"}

    csv_out = (await client.get(f"/api/merchants/{mid}/payout-batches/{b['id']}/results.csv",
                                headers=owner["headers"])).text
    assert "EMP-1" in csv_out and "Completed" in csv_out and "62012345678" not in csv_out
    await assert_ledger_consistent()


async def test_staff_batch_waits_for_the_owner_and_rejection_moves_nothing(client: AsyncClient, business_user: dict,
                                                                           funded_user: dict):
    owner = business_user
    mid = await _merchant(client, owner, funded_user)
    staff = await signup_business(client, "Finance Person")
    async with get_session_factory()() as db:
        db.add(MerchantStaff(merchant_id=uuid.UUID(mid), invite_code=uuid.uuid4().hex,
                             user_id=uuid.UUID(staff["user"]["id"]), name="Finance Person", role="finance",
                             status="active"))
        await db.commit()
    start = await _balance(mid)
    b = (await _upload(client, staff, mid, HEADER + row("Thandi", "Mokoena", "62012345678", "30.00"))).json()
    r = await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/submit", json={"pin": TEST_PIN},
                          headers=staff["headers"])
    assert r.json()["status"] == "pending_approval", r.text
    assert await _balance(mid) == start
    # Staff can't approve; the owner can.
    assert (await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/approve", json={"pin": TEST_PIN},
                              headers=staff["headers"])).status_code == 403
    r = await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/approve", json={"pin": TEST_PIN},
                          headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    assert await _balance(mid) < start

    # A second staff batch, rejected by the owner: nothing moves, rows skipped.
    before = await _balance(mid)
    b2 = (await _upload(client, staff, mid, HEADER + row("Sipho", "Dube", "62098765432", "10.00"), name="Suppliers")).json()
    await client.post(f"/api/merchants/{mid}/payout-batches/{b2['id']}/submit", json={"pin": TEST_PIN},
                      headers=staff["headers"])
    r = await client.post(f"/api/merchants/{mid}/payout-batches/{b2['id']}/reject", json={"reason": "Wrong month"},
                          headers=owner["headers"])
    assert r.json()["status"] == "rejected" and r.json()["counts"]["skipped"] == 1
    assert await _balance(mid) == before


async def test_a_batch_bigger_than_the_balance_is_refused_up_front(client: AsyncClient, business_user: dict,
                                                                   funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    start = await _balance(mid)
    b = (await _upload(client, business_user, mid, HEADER + row("Thandi", "Mokoena", "62012345678", "250.00")
                       + row("Sipho", "Dube", "62098765432", "250.00"))).json()
    r = await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.status_code == 409 and "Not enough ZAR" in r.json()["error"]
    assert (await _detail(client, business_user, mid, b["id"]))["status"] == "draft"
    assert await _balance(mid) == start


async def test_a_row_that_fails_at_payment_time_moves_no_money_for_that_row(client: AsyncClient, business_user: dict,
                                                                            funded_user: dict):
    """A row valid at upload can still be refused when paying — here by the business's per-payment limit
    (transaction_limits `merchant_payout`): that row fails with the reason and no money; the others are paid."""
    from sqlalchemy import text

    mid = await _merchant(client, business_user, funded_user)
    start = await _balance(mid)
    async with get_session_factory()() as db:
        await db.execute(text("INSERT INTO transaction_limits (id, product, country_code, currency, kyc_level, "
                              "per_transaction_max, active, created_at, updated_at) VALUES (gen_random_uuid(), "
                              "'merchant_payout', 'ZA', 'ZAR', 0, 18.00, true, now(), now())"))
        await db.commit()
    try:
        csv_text = HEADER + row("Thandi", "Mokoena", "62012345678", "10.00") + row("Sipho", "Dube", "62098765432", "25.00")
        b = (await _upload(client, business_user, mid, csv_text)).json()
        assert b["validCount"] == 2
        r = await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/submit", json={"pin": TEST_PIN},
                              headers=business_user["headers"])
        b = r.json()
        assert b["status"] == "completed" and b["counts"]["created"] == 1 and b["counts"]["failed"] == 1, r.text
        failed = next(i for i in b["items"] if i["status"] == "failed")
        assert failed["line"] == 2 and failed["error"] and failed["payout"] is None
        spent = start - await _balance(mid)
        assert Decimal("10.00") <= spent < Decimal("25.00")  # only the paid row (+ its fee)
        await assert_ledger_consistent()
    finally:
        async with get_session_factory()() as db:
            await db.execute(text("DELETE FROM transaction_limits WHERE product='merchant_payout' AND country_code='ZA' "
                                  "AND per_transaction_max=18.00"))
            await db.commit()


async def test_big_batches_run_in_the_worker_and_execution_is_idempotent(client: AsyncClient, business_user: dict,
                                                                         funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    n = batches.INLINE_MAX + 5
    csv_text = HEADER + "".join(row(f"Worker{i:02d}", "Staff", f"6201234{i:04d}", "2.00") for i in range(n))
    b = (await _upload(client, business_user, mid, csv_text, name="Casual wages")).json()
    assert b["validCount"] == n
    r = await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/submit", json={"pin": TEST_PIN},
                          headers=business_user["headers"])
    assert r.json()["status"] == "processing" and r.json()["counts"]["created"] == 0
    await _drain()
    d = await _detail(client, business_user, mid, b["id"])
    assert d["status"] == "completed" and d["counts"]["created"] == n
    # Running the job again (a worker retry) pays nobody twice.
    async with get_session_factory()() as db:
        await batches.execute(db, b["id"])
        await db.commit()
        made = (await db.execute(select(func.count(Payout.id)).join(
            PayoutBatchItem, PayoutBatchItem.payout_id == Payout.id).where(
            PayoutBatchItem.batch_id == uuid.UUID(b["id"])))).scalar_one()
    assert made == n
    await assert_ledger_consistent()


async def test_other_businesses_cant_see_or_touch_a_batch(client: AsyncClient, business_user: dict,
                                                          other_business_user: dict, funded_user: dict):
    mid = await _merchant(client, business_user, funded_user)
    b = (await _upload(client, business_user, mid, HEADER + row("Thandi", "Mokoena", "62012345678", "5.00"))).json()
    other = other_business_user
    assert (await client.get(f"/api/merchants/{mid}/payout-batches/{b['id']}", headers=other["headers"])).status_code in (403, 404)
    assert (await client.post(f"/api/merchants/{mid}/payout-batches/{b['id']}/submit", json={"pin": TEST_PIN},
                              headers=other["headers"])).status_code in (403, 404)
    # Bad files are refused with a clear message.
    r = await _upload(client, business_user, mid, "name,amount\nx,1\n")
    assert r.status_code == 400 and "Missing column" in r.json()["error"]
    r = await _upload(client, business_user, mid, HEADER)
    assert r.status_code == 400
