"""Card top-ups across Southern Africa (sandbox acquirer): credit once, fraud checks, hold before money
leaves, review decisions, chargebacks, settlement into the safeguarding trust account, and the switches."""
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.integrations import card_acquirers as acq
from app.ledger import funds
from app.models.ledger import LedgerAccount
from app.models.wallet import WalletCard
from app.payments import card_topup
from tests.conftest import set_test_pin, unique_email, unique_phone, unique_username
from tests.test_commerce import _sql

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def card_rails(monkeypatch):
    """Sandbox card acquirer; DPO Pay live for Botswana; Botswana open for these tests."""
    s = get_settings()
    monkeypatch.setattr(s, "card_topup_mode", "sandbox")
    monkeypatch.setattr(s, "card_topup_fee_percent", Decimal("0"))  # fee covered in its own test

    async def no_feed():
        return None  # tests never call the FX feed: the caps use the built-in conservative rates

    from app.services import fx_feed

    monkeypatch.setattr(fx_feed, "cached_mids", no_feed)
    await _sql("INSERT INTO payment_providers (code, name, provider_type, country_code, currencies, methods, mode, "
               "status, webhook_status, limits) VALUES ('dpo', 'DPO Pay (Southern Africa)', 'psp', 'BW', "
               "'[\"BWP\", \"USD\"]', '[\"card\"]', 'sandbox', 'active', 'configured', '{}') "
               "ON CONFLICT (code) DO UPDATE SET status='active'")
    await _sql("INSERT INTO provider_countries (provider_id, country_code, capabilities, currencies, status) "
               "SELECT id, 'BW', '[\"collect_card\"]', '[\"BWP\", \"USD\"]', 'live' FROM payment_providers "
               "WHERE code='dpo' ON CONFLICT (provider_id, country_code) DO UPDATE SET status='live'")
    from app.models.platform import Country

    async with get_session_factory()() as db:
        before = (await db.get(Country, "BW")).status
    await _sql("UPDATE countries SET status='pilot' WHERE code='BW'")
    yield
    await _sql("UPDATE countries SET status=:s WHERE code='BW'", s=before)
    await _sql("UPDATE payment_providers SET status='inactive' WHERE code='dpo'")


async def _bw_user(client: AsyncClient, *, kyc: bool = True, name: str = "Kagiso Molefe") -> dict:
    r = await client.post("/api/auth/signup", json={
        "name": name, "email": unique_email(), "username": unique_username(), "password": "password123",
        "phone": unique_phone("BW"), "residenceCountry": "BW", "acceptTerms": True})
    assert r.status_code == 201, r.text
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    await set_test_pin(client, headers)
    uid = r.json()["user"]["id"]
    if kyc:
        await _sql("UPDATE users SET kyc_status='approved', kyc_full_name=:n WHERE id=:id", n=name, id=uid)
    await client.get("/api/cards", headers=headers)  # creates the USD core + BWP local wallets
    return {"headers": headers, "id": uid}


async def _wallet(user_id: str, currency: str) -> WalletCard:
    async with get_session_factory()() as db:
        return (await db.execute(select(WalletCard).where(WalletCard.user_id == user_id,
                                                          WalletCard.currency == currency))).scalars().first()


async def _paid(client: AsyncClient, u: dict, amount: str = "200.00", **sim) -> dict:
    r = await client.post("/api/wallet/topup/card", json={"amount": amount}, headers=u["headers"])
    assert r.status_code == 200, r.text
    ref = r.json()["reference"]
    assert r.json()["currency"] == "BWP" and "sandbox=1" in r.json()["redirectUrl"]
    s = await client.post(f"/api/dev/card-topup/{ref}", json={"status": "paid", **sim}, headers=u["headers"])
    assert s.status_code == 200, s.text
    return s.json()


async def test_card_topup_credits_local_wallet_once(client: AsyncClient, card_rails):
    u = await _bw_user(client)
    opts = (await client.get("/api/wallet/topup/card/options", headers=u["headers"])).json()
    assert opts["available"] and opts["currency"] == "BWP" and opts["holdHours"] == 72
    out = await _paid(client, u)
    assert out["status"] == "completed" and out["credited"] == "200.00" and out["availableToSendAt"]
    assert (await _wallet(u["id"], "BWP")).balance == Decimal("200.00")
    # Status checks and repeated notifications never credit twice.
    ref = out["reference"]
    assert (await client.get(f"/api/wallet/topup/card/{ref}", headers=u["headers"])).json()["status"] == "completed"
    await client.post(f"/api/webhooks/card-topup/dpo?ref={ref}")
    assert (await _wallet(u["id"], "BWP")).balance == Decimal("200.00")
    async with get_session_factory()() as db:
        clearing = (await db.execute(select(LedgerAccount).where(LedgerAccount.code == "clearing:sandbox:BWP"))).scalar_one()
        assert clearing.balance >= Decimal("200.00")


async def test_card_money_is_spendable_but_held_from_leaving(client: AsyncClient, card_rails):
    u = await _bw_user(client)
    ref = (await _paid(client, u))["reference"]
    wallet = await _wallet(u["id"], "BWP")
    async with get_session_factory()() as db:
        w = await db.get(WalletCard, wallet.id)
        await funds.require(db, w, Decimal("150"), what="pay")  # spending: fine
        with pytest.raises(funds.NoFunds) as e:
            await funds.require(db, w, Decimal("150"), what="send money", outbound=True)
        assert e.value.code == "funds_on_hold"
    # Hold over: it can leave.
    await _sql("UPDATE funding_requests SET funds_available_at = now() - interval '1 minute' WHERE reference=:r", r=ref)
    async with get_session_factory()() as db:
        w = await db.get(WalletCard, wallet.id)
        await funds.require(db, w, Decimal("150"), what="send money", outbound=True)


async def test_name_mismatch_goes_to_review_then_refund(client: AsyncClient, card_rails, admin: dict):
    u = await _bw_user(client)
    out = await _paid(client, u, holder_name="John Smith")
    assert out["status"] == "review"
    assert (await _wallet(u["id"], "BWP")).balance == Decimal("0")
    lst = (await client.get("/api/admin/card-topups?status=review", headers=admin["headers"])).json()
    assert any(x["reference"] == out["reference"] and "doesn't match" in x["reason"] for x in lst)
    r = await client.post(f"/api/admin/card-topups/{out['reference']}/decision",
                          json={"decision": "refund", "note": "Third-party card"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["status"] == "refunded", r.text
    assert (await _wallet(u["id"], "BWP")).balance == Decimal("0")


async def test_initials_on_the_card_still_match():
    assert card_topup.name_matches("K MOLEFE", "Kagiso Molefe")
    assert card_topup.name_matches("MOLEFE/KAGISO", "Kagiso Thabo Molefe")
    assert not card_topup.name_matches("J SMITH", "Kagiso Molefe")
    assert not card_topup.name_matches(None, "Kagiso Molefe")


async def test_gates_kyc_country_cap_and_production(client: AsyncClient, card_rails, user: dict, monkeypatch):
    # Not verified.
    u = await _bw_user(client, kyc=False)
    r = await client.post("/api/wallet/topup/card", json={"amount": "100"}, headers=u["headers"])
    assert r.status_code == 403 and "Verify your ID" in r.json()["error"]
    assert (await client.get("/api/wallet/topup/card/options", headers=u["headers"])).json()["needsKyc"]
    # South Africa: Stitch coverage isn't live in this test → refused.
    await _sql("UPDATE users SET kyc_status='approved', kyc_full_name='Test User' WHERE id=:id", id=user["user"]["id"])
    r = await client.post("/api/wallet/topup/card", json={"amount": "100"}, headers=user["headers"])
    assert r.status_code == 403
    # New card: daily cap (USD 100 by default; BWP 2000 is far above it).
    v = await _bw_user(client)
    r = await client.post("/api/wallet/topup/card", json={"amount": "2000"}, headers=v["headers"])
    assert r.status_code == 403 and "daily card top-up limit" in r.json()["error"]
    # Below the minimum.
    r = await client.post("/api/wallet/topup/card", json={"amount": "5"}, headers=v["headers"])
    assert r.status_code == 400
    # The sandbox is never used in production.
    monkeypatch.setattr(get_settings(), "env", "production")
    assert acq.mode() == "off"


async def test_chargeback_claws_back_and_books_the_loss(client: AsyncClient, card_rails, admin: dict):
    u = await _bw_user(client)
    ref = (await _paid(client, u))["reference"]
    # The customer spent most of it before the chargeback (simulated: wallet down to 50).
    wallet = await _wallet(u["id"], "BWP")
    async with get_session_factory()() as db:
        from app.ledger import accounts as ledger_accounts
        from app.ledger import posting

        w = await db.get(WalletCard, wallet.id)
        await posting.post(db, kind="test_spend", description="spent at a shop", legs=[
            posting.debit(await ledger_accounts.wallet_account(db, w), Decimal("150")),
            posting.credit(await ledger_accounts.adjustments(db, "BWP"), Decimal("150"))])
        await db.commit()
    r = await client.post(f"/api/admin/card-topups/{ref}/chargeback", json={"reason": "Card reported stolen"},
                          headers=admin["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "charged_back" and r.json()["fromWallet"] == "50.00" and r.json()["loss"] == "150.00"
    w = await _wallet(u["id"], "BWP")
    assert w.balance == Decimal("0") and w.flagged
    # Idempotent.
    again = await client.post(f"/api/admin/card-topups/{ref}/chargeback", json={}, headers=admin["headers"])
    assert again.json()["status"] == "charged_back"


async def test_settlement_moves_clearing_into_the_trust_account(client: AsyncClient, card_rails, admin: dict):
    u = await _bw_user(client)
    await _paid(client, u, amount="300.00")
    body = {"acquirer": "sandbox", "currency": "BWP", "gross": "300.00", "fee": "9.00",
            "statementReference": f"STL-{u['id'][:8]}"}
    r = await client.post("/api/admin/card-topups/settlements", json=body, headers=admin["headers"])
    assert r.status_code == 201, r.text
    async with get_session_factory()() as db:
        bank = (await db.execute(select(LedgerAccount).where(
            LedgerAccount.code == "treasury:local_bank:BWP"))).scalar_one()
        assert bank.balance >= Decimal("291.00")
    dup = await client.post("/api/admin/card-topups/settlements", json=body, headers=admin["headers"])
    assert dup.status_code == 409


async def test_unpaid_checkout_expires(client: AsyncClient, card_rails):
    u = await _bw_user(client)
    ref = (await client.post("/api/wallet/topup/card", json={"amount": "100"}, headers=u["headers"])).json()["reference"]
    await _sql("UPDATE funding_requests SET created_at = now() - interval '3 hours' WHERE reference=:r", r=ref)
    async with get_session_factory()() as db:
        f = await card_topup.lock(db, ref)
        assert await card_topup.refresh(db, f) == "failed"
        await db.commit()
    # Unknown references in notifications are ignored, not errors.
    r = await client.post("/api/webhooks/card-topup/dpo?ref=CTU-NOPE")
    assert r.status_code == 200 and r.json()["status"] == "ignored"
    assert (await client.post("/api/webhooks/card-topup/unknown")).status_code == 404


def test_country_routing(monkeypatch):
    assert acq.COUNTRY_ACQUIRERS["ZA"] == ["stitch_card", "dpo"]
    assert all(acq.acquirer_for(c) == "dpo" for c in ("BW", "NA", "ZM", "MW", "ZW", "KE", "UG", "TZ", "RW", "GH",
                                                      "NG", "CI", "ET", "MU"))
    assert acq.acquirer_for("MZ") is None and acq.acquirer_for("EG") is None  # DPO not confirmed there
    monkeypatch.setattr(get_settings(), "card_topup_mode", "live")
    assert acq.candidates("ZA") == ["dpo"]  # Stitch's card API isn't built: South Africa runs on DPO



async def test_payment_link_paid_by_card_through_the_live_acquirer(client: AsyncClient, card_rails, monkeypatch):
    """ACQUIRER_ENV=live: the link owner's country picks the acquirer (DPO Pay for Botswana); the payer goes to
    the acquirer's page and the payment is booked only after we confirm it with the acquirer."""
    monkeypatch.setattr(get_settings(), "acquirer_env", "live")
    monkeypatch.setattr(acq, "mode", lambda: "live")
    monkeypatch.setattr(acq, "client", lambda code: acq.SandboxAcquirer())
    owner = await _bw_user(client)
    r = await client.post("/api/payment-links", json={"amount": "150.00", "currency": "BWP", "description": "Catering"},
                          headers=owner["headers"])
    assert r.status_code == 201, r.text
    link = r.json()
    assert link["cardCheckout"] is True
    r = await client.post(f"/api/payment-links/{link['id']}/checkout",
                          json={"payerName": "Neo Dube", "payerEmail": "neo@example.com"})
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    assert r.json()["redirectUrl"] and r.json()["mode"] == "live"
    # Not paid yet.
    assert (await client.get(f"/api/payment-links/{link['id']}/checkout/{ref}")).json()["status"] == "pending"
    await acq.SandboxAcquirer.set_result(ref, status="paid", amount="150.00", currency="BWP", holderName="Neo Dube",
                                         last4="1111")
    # The notification only triggers our own check; then the status call sees it booked once.
    assert (await client.post(f"/api/webhooks/acquirer/dpo?ref={ref}")).json()["status"] == "completed"
    assert (await client.get(f"/api/payment-links/{link['id']}/checkout/{ref}")).json()["status"] == "completed"
    # Credited once, less the standard payment-link fee (the same fee rule as any link payment).
    from app.db.base import get_session_factory
    from app.network import fees

    async with get_session_factory()() as db:
        fee = (await fees.compute(db, "payment_link", Decimal("150.00"), currency="BWP", country="BW", method="card")).fee
    assert (await _wallet(owner["id"], "BWP")).balance == Decimal("150.00") - fee


async def test_default_card_fee_when_no_admin_rule(client: AsyncClient, card_rails, monkeypatch):
    monkeypatch.setattr(get_settings(), "card_topup_fee_percent", Decimal("3.0"))
    u = await _bw_user(client)
    assert (await client.get("/api/wallet/topup/card/options", headers=u["headers"])).json()["feePercent"] == "3.00"
    out = await _paid(client, u, amount="100.00")
    assert out["credited"] == "97.00"
    assert (await _wallet(u["id"], "BWP")).balance == Decimal("97.00")


def test_auto_modes_follow_secrets(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("OWNER_EMAIL", "owner@bukkapay.example")  # production requires it
    # Only the values given here: not the test session's env (conftest sets STITCH_WALLET_RAILS) nor a local .env.
    for var in ("STITCH_WALLET_RAILS", "CARD_TOPUP_MODE", "PAYNOW_MODE", "YELLOWCARD_ENV", "RAIN_ENV", "ACQUIRER_ENV",
                "DPO_COMPANY_TOKEN", "DPO_SERVICE_TYPE", "PAYNOW_INTEGRATION_ID", "PAYNOW_INTEGRATION_KEY",
                "YELLOWCARD_API_KEY", "YELLOWCARD_API_SECRET", "RAIN_API_KEY", "STITCH_CLIENT_ID",
                "STITCH_CLIENT_SECRET", "BUKKAPAY_ACCOUNT_NUMBER"):
        monkeypatch.delenv(var, raising=False)

    base = {"ENV": "production", "DATABASE_URL": "postgresql://x/y", "SECRET_KEY": "k" * 40, "REDIS_URL": "redis://r",
            "ADMIN_API_KEY": "a" * 40, "ALLOWED_ORIGINS": "https://app.bukkapay.com", "CARD_DATA_KEY": "c" * 44}
    off = Settings(_env_file=None, **base)
    assert (off.card_topup_mode, off.paynow_mode, off.yellowcard_env, off.rain_env) == ("off", "off", "mock", "sandbox")
    assert off.stitch_wallet_rails is False and not off.acquirer_env
    on = Settings(_env_file=None, **base, DPO_COMPANY_TOKEN="t", DPO_SERVICE_TYPE="s", PAYNOW_INTEGRATION_ID="1",
                  PAYNOW_INTEGRATION_KEY="k", YELLOWCARD_API_KEY="y", YELLOWCARD_API_SECRET="z", RAIN_API_KEY="r",
                  STITCH_CLIENT_ID="c", STITCH_CLIENT_SECRET="d", BUKKAPAY_ACCOUNT_NUMBER="123")
    assert (on.card_topup_mode, on.paynow_mode, on.yellowcard_env, on.rain_env) == ("live", "live", "production",
                                                                                    "production")
    assert on.acquirer_env == "live" and on.stitch_wallet_rails is True
    explicit = Settings(_env_file=None, **base, DPO_COMPANY_TOKEN="t", DPO_SERVICE_TYPE="s", CARD_TOPUP_MODE="off")
    assert explicit.card_topup_mode == "off"  # an explicit choice wins
