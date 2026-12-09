"""Autopays pay on their due dates — once per due date, from the chosen wallet, to a BukkaPay customer or business —
retry when money is short, then pause and tell the customer. Pause, resume, skip, cancel and edit all work, and the
ledger stays balanced."""
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select, text

from app.autopays import service as autopays
from app.db.base import get_session_factory
from app.models.loyalty import AutoPay, AutoPayRun
from tests.conftest import TEST_PIN, fund_card
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_network import signup


async def _tick(at: datetime, ap: dict) -> str:
    """The worker's step for this test's autopay only (other tests' autopays share the database)."""
    async with get_session_factory()() as db:
        a = (await db.execute(select(AutoPay).where(AutoPay.id == uuid.UUID(ap["id"])).with_for_update())).scalar_one()
        out = await autopays.process(db, a, at)
        await db.commit()
    return out


def _at(d: date, hours: int = 7) -> datetime:
    return datetime(d.year, d.month, d.day, hours, tzinfo=UTC)


def test_month_steps_keep_the_day():
    assert autopays.add_period(date(2027, 1, 31), "monthly", 1) == date(2027, 2, 28)
    assert autopays.add_period(date(2027, 1, 31), "monthly", 2) == date(2027, 3, 31)
    assert autopays.add_period(date(2028, 2, 29), "yearly", 1) == date(2029, 2, 28)
    assert autopays.add_period(date(2027, 1, 1), "weekly", 2) == date(2027, 1, 15)


async def _setup(client, *, amount="50.00", fund="500.00", **extra):
    payer, payee = await signup(client), await signup(client)
    await fund_card(payer["card_id"], fund)
    start = datetime.now(UTC).date() + timedelta(days=1)
    r = await client.post("/api/autopays", headers=payer["headers"], json={
        "billName": "Rent share", "amount": amount, "frequency": "monthly", "startDate": start.isoformat(),
        "payee": {"type": "wallet", "to": payee["user"]["walletId"]}, "fromCardId": payer["card_id"], "pin": TEST_PIN,
        **extra})
    assert r.status_code == 201, r.text
    return payer, payee, r.json(), start


async def test_pays_once_per_due_date_then_schedules_the_next(client: AsyncClient):
    payer, payee, ap, start = await _setup(client, maxPayments=2)
    assert ap["status"] == "active" and ap["nextDueDate"] == start.isoformat() and ap["payee"]["type"] == "wallet"
    assert (await _tick(_at(start) - timedelta(days=1), ap)) == "not_due"  # not due yet
    out = await _tick(_at(start), ap)
    assert out == "paid"
    assert await _tick(_at(start), ap) == "not_due"  # same tick again: nothing (next date is a month away)
    assert await card_balance(payer["card_id"]) == Decimal("450.00")
    detail = (await client.get(f"/api/autopays/{ap['id']}", headers=payer["headers"])).json()
    assert detail["paymentsMade"] == 1 and detail["runs"][0]["status"] == "paid"
    nxt = date.fromisoformat(detail["nextDueDate"])
    assert nxt == autopays.add_period(start, "monthly", 1)
    assert await _tick(_at(nxt), ap) == "paid"
    detail = (await client.get(f"/api/autopays/{ap['id']}", headers=payer["headers"])).json()
    assert detail["status"] == "ended" and detail["paymentsMade"] == 2  # maxPayments reached
    assert await card_balance(payer["card_id"]) == Decimal("400.00")
    await assert_ledger_consistent()


async def test_a_crash_after_paying_never_pays_twice(client: AsyncClient):
    payer, _payee, ap, start = await _setup(client)
    assert await _tick(_at(start), ap) == "paid"
    # Simulate a worker that paid but crashed before moving the schedule on.
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE auto_pays SET periods_elapsed = 0, next_payment_date = :t WHERE id = :i"),
                         {"t": _at(start), "i": uuid.UUID(ap["id"])})
        await db.commit()
    assert await _tick(_at(start), ap) == "already_done"
    assert await card_balance(payer["card_id"]) == Decimal("450.00")


async def test_short_of_money_retries_then_pauses(client: AsyncClient):
    payer, _payee, ap, start = await _setup(client, amount="80.00", fund="20.00")
    t = _at(start)
    assert await _tick(t, ap) == "retrying"
    assert await _tick(t + timedelta(hours=1), ap) == "waiting_retry"  # waiting for the retry time
    assert await _tick(t + timedelta(hours=6), ap) == "retrying"
    assert await _tick(t + timedelta(hours=24), ap) == "failed"
    detail = (await client.get(f"/api/autopays/{ap['id']}", headers=payer["headers"])).json()
    assert detail["status"] == "paused" and "3 tries" in detail["pausedReason"]
    assert detail["runs"][0]["status"] == "failed" and detail["runs"][0]["attempts"] == 3
    assert await card_balance(payer["card_id"]) == Decimal("20.00")  # nothing taken


async def test_retry_succeeds_after_top_up(client: AsyncClient):
    payer, _payee, ap, start = await _setup(client, amount="80.00", fund="20.00")
    assert await _tick(_at(start), ap) == "retrying"
    await fund_card(payer["card_id"], "100.00")
    assert await _tick(_at(start) + timedelta(hours=6), ap) == "paid"
    assert await card_balance(payer["card_id"]) == Decimal("40.00")


async def test_pause_resume_skip_cancel_and_edit(client: AsyncClient):
    payer, _payee, ap, start = await _setup(client)
    base = f"/api/autopays/{ap['id']}"
    r = await client.post(f"{base}/skip", headers=payer["headers"])
    assert r.status_code == 200 and r.json()["nextDueDate"] == autopays.add_period(start, "monthly", 1).isoformat()
    assert r.json()["runs"][0]["status"] == "skipped"
    assert await _tick(_at(start), ap) == "not_due"  # skipped: nothing paid on the first date
    assert (await client.post(f"{base}/pause", headers=payer["headers"])).json()["status"] == "paused"
    assert (await client.post(f"{base}/resume", headers=payer["headers"])).json()["status"] == "active"
    # Editing needs the PIN; the amount changes for the next payment.
    assert (await client.patch(base, headers=payer["headers"], json={"amount": "75.00"})).status_code in (400, 401, 403)
    r = await client.patch(base, headers=payer["headers"], json={"amount": "75.00", "pin": TEST_PIN})
    assert r.status_code == 200 and r.json()["amount"] == "75.00"
    assert (await client.post(f"{base}/cancel", headers=payer["headers"])).json()["status"] == "cancelled"
    assert (await client.post(f"{base}/resume", headers=payer["headers"])).status_code == 409
    # Someone else's autopay is invisible.
    other = await signup(client)
    assert (await client.get(base, headers=other["headers"])).status_code == 404


async def test_setup_needs_pin_and_a_real_payee(client: AsyncClient):
    payer = await signup(client)
    body = {"billName": "Gym", "amount": "30.00", "frequency": "monthly", "fromCardId": payer["card_id"],
            "payee": {"type": "wallet", "to": "@nobody-here-xyz"}}
    assert (await client.post("/api/autopays", headers=payer["headers"], json=body)).status_code in (400, 401, 403)
    r = await client.post("/api/autopays", headers=payer["headers"], json={**body, "pin": TEST_PIN})
    assert r.status_code == 404
    r = await client.post("/api/autopays", headers=payer["headers"], json={
        **body, "pin": TEST_PIN, "payee": {"type": "wallet", "to": payer["user"]["walletId"]}})
    assert r.status_code == 400  # not to yourself


async def test_switched_off_in_admin_means_payments_wait(client: AsyncClient, admin: dict):
    payer, _payee, ap, start = await _setup(client)
    await client.patch("/api/admin/feature-flags/autopays", json={"status": "maintenance"}, headers=admin["headers"])
    async with get_session_factory()() as db:
        assert await autopays.run_due(db, now=_at(start)) == {"feature_off": 1}
        await db.commit()
    assert await card_balance(payer["card_id"]) == Decimal("500.00")  # waited
    await client.patch("/api/admin/feature-flags/autopays", json={"status": "live"}, headers=admin["headers"])
    async with get_session_factory()() as db:
        await autopays.run_due(db, now=_at(start))
        await db.commit()
    assert await card_balance(payer["card_id"]) == Decimal("450.00")


async def test_reminders_go_once_per_due_date(client: AsyncClient):
    payer, _payee, ap, start = await _setup(client, fund="10.00")
    async with get_session_factory()() as db:
        assert await autopays.remind_upcoming(db, now=_at(start) - timedelta(days=1)) >= 1
        await db.commit()
    async with get_session_factory()() as db:
        a = await db.get(AutoPay, uuid.UUID(ap["id"]))
        assert a is not None and a.last_reminded_for == start
        assert await autopays.remind_upcoming(db, now=_at(start) - timedelta(days=1)) == 0
        runs = (await db.execute(select(AutoPayRun).where(AutoPayRun.autopay_id == a.id))).scalars().all()
        assert runs == []  # reminders don't create runs
