"""Admin money actions over HTTP: settling a withdrawal by hand (once, the right permission), failing a cross-border
transfer (refused once settled), restricting wallets (a blocked or flagged wallet can't pay; unblocking is
maker-checker), and payment links (an admin can only cancel or reactivate, never mark paid; a link that took money
can't be deleted)."""
import uuid
from decimal import Decimal

from httpx import AsyncClient

from tests.conftest import TEST_PIN, fund_card
from tests.test_ledger import assert_ledger_consistent, card_balance, stitch_sandbox  # noqa: F401
from tests.test_network import named_admin, signup
from tests.test_rails_compliance import _send, _setup


async def _withdraw(client, u) -> str:
    r = await client.post("/api/wallet/withdraw/stitch", json={
        "walletCardId": u["card_id"], "amount": "100.00", "bankId": "fnb", "accountNumber": "62000000000",
        "accountName": "Ledger User", "pin": TEST_PIN}, headers={**u["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    return r.json()["reference"]


async def test_withdrawal_is_confirmed_once_by_finance_only(client: AsyncClient, admin: dict, stitch_sandbox):  # noqa: F811
    u = await signup(client, kyc_level=2)
    await fund_card(u["card_id"], "500.00")
    ref = await _withdraw(client, u)
    rows = (await client.get("/api/admin/withdrawal-requests", params={"status": "submitted"}, headers=admin["headers"])).json()
    w = next(x for x in rows if x["reference"] == ref)
    support = await named_admin(client, admin, "customer_support")
    assert (await client.post(f"/api/admin/withdrawal-requests/{w['id']}/confirm", headers=support["headers"])).status_code == 403
    r = await client.post(f"/api/admin/withdrawal-requests/{w['id']}/confirm", headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    again = await client.post(f"/api/admin/withdrawal-requests/{w['id']}/confirm", headers=admin["headers"])
    assert again.status_code == 409  # settled once only
    assert (await client.post(f"/api/admin/withdrawal-requests/{uuid.uuid4()}/confirm", headers=admin["headers"])).status_code == 404
    await assert_ledger_consistent()


async def test_failing_a_transfer_refunds_the_sender_exactly_once(client: AsyncClient, admin: dict):
    sender, recipient = await _setup(client)
    before = await card_balance(sender["card_id"])
    r = await _send(client, sender, recipient)
    assert r.status_code == 200, r.text
    ref, status = r.json()["reference"], r.json()["status"]
    assert status in ("sender_debited", "instructed"), status  # not delivered yet
    support = await named_admin(client, admin, "customer_support")
    assert (await client.post(f"/api/admin/cross-border-transfers/{ref}/fail", json={"reason": "test"},
                              headers=support["headers"])).status_code == 403
    r = await client.post(f"/api/admin/cross-border-transfers/{ref}/fail", json={"reason": "rail confirmed failure"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "reversed", r.text
    assert await card_balance(sender["card_id"]) == before  # amount and fee back
    again = await client.post(f"/api/admin/cross-border-transfers/{ref}/fail", json={"reason": "clicked twice"},
                              headers=admin["headers"])
    assert again.status_code == 200 and again.json()["status"] == "reversed"
    assert await card_balance(sender["card_id"]) == before  # refunded once, not twice
    await assert_ledger_consistent()


async def test_blocked_or_flagged_wallets_cant_pay_and_unblock_needs_a_checker(client: AsyncClient, admin: dict):
    owner, payer = await signup(client), await signup(client)
    await fund_card(payer["card_id"], "300.00")
    link = (await client.post("/api/payment-links", json={"amount": "20.00", "allowPartialPayment": True},
                              headers=owner["headers"])).json()

    async def pay():
        return await client.post(f"/api/payment-links/{link['id']}/pay-wallet", json={"pin": TEST_PIN, "amount": "5.00"},
                                 headers={**payer["headers"], "Idempotency-Key": uuid.uuid4().hex})

    assert (await client.patch(f"/api/admin/wallets/{payer['card_id']}/block", headers=admin["headers"])).status_code == 200
    assert (await pay()).status_code == 403
    r = await client.patch(f"/api/admin/wallets/{payer['card_id']}/unblock", headers=admin["headers"])
    assert r.status_code == 200 and r.json()["pendingApproval"] is True  # maker-checker, not an instant unblock
    assert (await pay()).status_code == 403  # still blocked until a second admin approves

    other = await signup(client)
    await fund_card(other["card_id"], "50.00")
    assert (await client.patch(f"/api/admin/wallets/{other['card_id']}/flag", headers=admin["headers"])).status_code == 200
    r = await client.post(f"/api/payment-links/{link['id']}/pay-wallet", json={"pin": TEST_PIN, "amount": "5.00"},
                          headers={**other["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 403
    assert (await client.patch(f"/api/admin/wallets/{other['card_id']}/unflag", headers=admin["headers"])).status_code == 200
    r = await client.post(f"/api/payment-links/{link['id']}/pay-wallet", json={"pin": TEST_PIN, "amount": "5.00"},
                          headers={**other["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    assert await card_balance(other["card_id"]) == Decimal("45.00")
    await assert_ledger_consistent()


async def test_admin_can_only_cancel_or_reactivate_links_and_never_delete_paid_ones(client: AsyncClient, admin: dict):
    owner, payer = await signup(client), await signup(client)
    await fund_card(payer["card_id"], "100.00")
    link = (await client.post("/api/payment-links", json={"amount": "40.00", "allowPartialPayment": True},
                              headers=owner["headers"])).json()
    url = f"/api/admin/payment-links/{link['id']}"
    for forged in ("paid", "partial", "expired", "nonsense"):
        r = await client.patch(f"{url}/status", json={"status": forged}, headers=admin["headers"])
        assert r.status_code == 400, (forged, r.text)  # status follows the money, never set by hand
    r = await client.post(f"/api/payment-links/{link['id']}/pay-wallet", json={"pin": TEST_PIN, "amount": "10.00"},
                          headers={**payer["headers"], "Idempotency-Key": uuid.uuid4().hex})
    assert r.status_code == 200, r.text
    r = await client.patch(f"{url}/status", json={"status": "cancelled"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["paymentLink"]["status"] == "cancelled", r.text
    r = await client.patch(f"{url}/status", json={"status": "pending"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["paymentLink"]["status"] == "partial"  # it already took R10
    assert (await client.delete(url, headers=admin["headers"])).status_code == 409  # money moved: a record now
    assert (await client.get(f"/api/payment-links/{link['id']}")).status_code == 200

    fresh = (await client.post("/api/payment-links", json={"amount": "5.00"}, headers=owner["headers"])).json()
    assert (await client.delete(f"/api/admin/payment-links/{fresh['id']}", headers=admin["headers"])).status_code == 200
    assert (await client.get(f"/api/payment-links/{fresh['id']}")).status_code == 404
