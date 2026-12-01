"""Smart dual-wallet card routing (LB local / IB USD) with auto-FX fallback,
split-aware clearing / reversal / refund, and the Rain collateral rebalancer."""

import json
import uuid
from decimal import Decimal

from httpx import AsyncClient
from sqlalchemy import select

from app.cards import issuers
from app.core.config import get_settings
from app.db.base import get_session_factory
from app.ledger import chart
from app.models.cards import CardAuthorization, IssuedCard, TreasuryRebalanceLog
from tests.conftest import TEST_PIN, fund_card
from tests.test_cards import authorize, card_holder, clear, event
from tests.test_ledger import assert_ledger_consistent, card_balance
from tests.test_trade import _rate
from tests.test_yellowcard import _no_market_mids


async def _routed(client: AsyncClient, ib: str = "0", lb: str = "0") -> dict:
    u = await card_holder(client, fund=None)  # card on the IB (USD) wallet; LB is the ZAR wallet
    if Decimal(ib):
        await fund_card(u["card_id"], ib)
    if Decimal(lb):
        await fund_card(u["local_card_id"], lb)
    return u


async def _auth(auth_id: str) -> CardAuthorization:
    async with get_session_factory()() as db:
        return (await db.execute(select(CardAuthorization)
                                 .where(CardAuthorization.issuer_authorization_id == auth_id))).scalar_one()


async def _fx_revenue() -> Decimal:
    async with get_session_factory()() as db:
        return (await chart.sys_account(db, "SYS_REVENUE_FX", "USD")).balance


async def _controls(client: AsyncClient, u: dict, **changes) -> dict:
    r = await client.patch(f"/api/issued-cards/{u['card'].id}/controls", json={"pin": TEST_PIN, **changes},
                           headers=u["headers"])
    assert r.status_code == 200, r.text
    return r.json()


# ─── Case A: local swipe ────────────────────────────────────────────────────


async def test_local_swipe_is_paid_from_lb_one_to_one(client: AsyncClient):
    u = await _routed(client, ib="50.00", lb="1000.00")
    a = await authorize(client, u["card"], "10.00", merchantAmount="180.00", merchantCurrency="ZAR")
    assert a["approved"] is True
    assert await card_balance(u["local_card_id"]) == Decimal("820.00")  # R180, no FX fee
    assert await card_balance(u["card_id"]) == Decimal("50.00")
    auth = await _auth(a["authorizationId"])
    assert auth.routing == "lb_first" and auth.secondary_wallet_card_id is None and auth.fx_spread == 0

    await clear(client, u["card"], a["authorizationId"], "10.00")
    auth = await _auth(a["authorizationId"])
    assert auth.status == "captured" and auth.held_amount == 0
    assert await card_balance(u["local_card_id"]) == Decimal("820.00")
    await assert_ledger_consistent()


async def test_local_swipe_short_on_lb_tops_up_from_ib_with_spread(client: AsyncClient):
    await _no_market_mids()
    await _rate("USD", "ZAR", "18.000000", "2")
    u = await _routed(client, ib="50.00", lb="90.00")
    fx_before = await _fx_revenue()
    a = await authorize(client, u["card"], "10.00", merchantAmount="180.00", merchantCurrency="ZAR")
    assert a["approved"] is True, a
    auth = await _auth(a["authorizationId"])
    # LB gives all R90 (= $5.00 of the bill); IB covers the other R90 at our rate + 2% spread.
    assert (auth.wallet_currency, auth.held_amount, auth.primary_billing_amount) == ("ZAR", Decimal("90.00"),
                                                                                     Decimal("5.00"))
    assert (auth.secondary_wallet_currency, auth.secondary_billing_amount) == ("USD", Decimal("5.00"))
    assert auth.secondary_held_amount == Decimal("5.11") and auth.secondary_fx_spread == Decimal("0.11")
    assert await card_balance(u["local_card_id"]) == Decimal("0.00")
    assert await card_balance(u["card_id"]) == Decimal("44.89")

    cards = (await client.get(f"/api/issued-cards/{u['card'].id}/authorizations", headers=u["headers"])).json()
    funding = next(c for c in cards if c["id"] == str(auth.id))["funding"]
    assert [leg["wallet"] for leg in funding["legs"]] == ["LB", "IB"]

    await clear(client, u["card"], a["authorizationId"], "10.00")
    auth = await _auth(a["authorizationId"])
    assert auth.status == "captured" and auth.held_amount == 0 and auth.secondary_held_amount == 0
    assert await _fx_revenue() - fx_before == Decimal("0.11")
    assert await card_balance(u["card_id"]) == Decimal("44.89")
    await assert_ledger_consistent()


# ─── Case B: USD / foreign swipe ────────────────────────────────────────────


async def test_usd_swipe_short_on_ib_converts_from_lb_and_buffer_comes_back(client: AsyncClient):
    await _no_market_mids()
    await _rate("ZAR", "USD", "0.055000", "2")
    u = await _routed(client, ib="5.00", lb="500.00")
    a = await authorize(client, u["card"], "10.00")
    assert a["approved"] is True, a
    auth = await _auth(a["authorizationId"])
    assert auth.routing == "ib_first"
    assert (auth.wallet_currency, auth.held_amount) == ("USD", Decimal("5.00"))
    # $5.00 + 2% spread = $5.11 -> R92.91, plus a 1.5% volatility buffer of R1.40.
    assert auth.secondary_wallet_amount == Decimal("92.91") and auth.secondary_fx_buffer == Decimal("1.40")
    assert auth.secondary_held_amount == Decimal("94.31")
    assert await card_balance(u["local_card_id"]) == Decimal("405.69")
    assert await card_balance(u["card_id"]) == Decimal("0.00")

    await clear(client, u["card"], a["authorizationId"], "10.00")
    assert await card_balance(u["local_card_id"]) == Decimal("407.09")  # buffer released
    assert (await _auth(a["authorizationId"])).status == "captured"
    await assert_ledger_consistent()


async def test_refund_goes_back_in_the_same_split(client: AsyncClient):
    await _no_market_mids()
    await _rate("ZAR", "USD", "0.055000", "2")
    u = await _routed(client, ib="5.00", lb="500.00")
    a = await authorize(client, u["card"], "10.00")
    await clear(client, u["card"], a["authorizationId"], "10.00")
    r = await event(client, "transaction.refunded", {
        "transactionId": "rf_" + uuid.uuid4().hex[:10], "cardId": u["card"].issuer_card_id, "amount": "10.00",
        "currency": "USD", "authorizationId": a["authorizationId"], "merchantName": "Corner Shop"})
    assert r["status"] == "processed"
    assert await card_balance(u["card_id"]) == Decimal("5.00")
    assert await card_balance(u["local_card_id"]) == Decimal("500.00")  # exactly what LB paid
    await assert_ledger_consistent()


async def test_reversal_releases_both_wallets(client: AsyncClient):
    await _no_market_mids()
    await _rate("ZAR", "USD", "0.055000", "2")
    u = await _routed(client, ib="5.00", lb="500.00")
    a = await authorize(client, u["card"], "10.00")
    r = await event(client, "authorization.reversed", {"authorizationId": a["authorizationId"]})
    assert r["status"] == "processed"
    assert await card_balance(u["card_id"]) == Decimal("5.00")
    assert await card_balance(u["local_card_id"]) == Decimal("500.00")
    assert (await _auth(a["authorizationId"])).status == "reversed"
    await assert_ledger_consistent()


async def test_declines_when_both_wallets_are_short_or_auto_fx_is_off(client: AsyncClient):
    await _no_market_mids()
    await _rate("ZAR", "USD", "0.055000", "2")
    u = await _routed(client, ib="5.00", lb="50.00")
    a = await authorize(client, u["card"], "10.00")
    assert a["approved"] is False and a["declineReason"] == "insufficient_funds"

    u2 = await _routed(client, ib="5.00", lb="500.00")
    assert (await _controls(client, u2, autoFx=False))["controls"]["autoFx"] is False
    a = await authorize(client, u2["card"], "10.00")
    assert a["approved"] is False and a["declineReason"] == "insufficient_funds"
    assert await card_balance(u2["local_card_id"]) == Decimal("500.00")
    await assert_ledger_consistent()


async def test_usd_first_priority_pays_local_swipes_from_ib(client: AsyncClient):
    u = await _routed(client, ib="50.00", lb="1000.00")
    await _controls(client, u, priority="usd_first")
    a = await authorize(client, u["card"], "10.00", merchantAmount="180.00", merchantCurrency="ZAR")
    assert a["approved"] is True
    assert await card_balance(u["card_id"]) == Decimal("40.00")
    assert await card_balance(u["local_card_id"]) == Decimal("1000.00")
    r = await client.patch(f"/api/issued-cards/{u['card'].id}/controls", json={"pin": TEST_PIN, "priority": "x"},
                           headers=u["headers"])
    assert r.status_code == 400


async def test_rain_v1_webhook_path_is_signed(client: AsyncClient):
    body = json.dumps({"authorizationId": "x", "cardId": "nope", "amount": "1.00", "currency": "USD"}).encode()
    r = await client.post("/api/v1/webhooks/rain/authorize", content=body,
                          headers={"X-Card-Issuer-Signature": "t=1,v1=bad"})
    # Routed to the Rain handler (an unknown card or bad signature), never approved.
    assert r.status_code in (200, 401, 404) and r.json() != {"detail": "Not Found"}, r.text
    if r.status_code == 200:
        assert r.json()["approved"] is False


# ─── treasury: Rain collateral ──────────────────────────────────────────────


async def test_rebalancer_flags_low_rain_collateral_and_books_the_transfer(client: AsyncClient, monkeypatch):
    from datetime import UTC, datetime

    from app.models.ledger import CustodianBalanceSnapshot
    from app.models.platform import Custodian
    from app.services import treasury_sync

    u = await _routed(client, ib="1000.00")
    async with get_session_factory()() as db:  # Yellow Card reports its USDC custody (statement / API)
        yc = Custodian(name="Yellow Card", country_code="ZA", institution_type="other", status="active")
        db.add(yc)
        await db.flush()
        db.add(CustodianBalanceSnapshot(custodian_id=yc.id, currency="USD", balance=Decimal("1000000.00"),
                                        as_of=datetime.now(UTC), source="api"))
        await db.commit()
    async with get_session_factory()() as db:
        snap = await treasury_sync.snapshot(db)
        assert snap.usd_liabilities >= Decimal("1000.00")
        row = await treasury_sync.run(db, trigger="manual")
        await db.commit()
        assert row.status in ("pending", "alert") and row.amount > 0  # alert mode: an admin sends it
        rain_before = (await chart.sys_account(db, "SYS_TREASURY_RAIN_USDC", "USD")).balance
    async with get_session_factory()() as db:
        done = await treasury_sync.complete(db, str(row.id), reference="0xabc123")
        await db.commit()
        assert done.status == "completed"
        rain_after = (await chart.sys_account(db, "SYS_TREASURY_RAIN_USDC", "USD")).balance
    assert rain_after - rain_before == row.amount.quantize(Decimal("0.01"))

    # Auto mode (mock Yellow Card in tests): sends and books by itself.
    monkeypatch.setattr(get_settings(), "treasury_rebalance_mode", "auto")
    monkeypatch.setattr(get_settings(), "rain_collateral_address", "So1anaCollateral111")
    await fund_card(u["card_id"], "100000.00")
    async with get_session_factory()() as db:
        row = await treasury_sync.run(db, trigger="auto")
        await db.commit()
        assert row is not None and row.provider_reference and row.provider_reference.startswith("MOCK-USDC-")
        logs = (await db.execute(select(TreasuryRebalanceLog))).scalars().all()
        assert len(logs) >= 2
    await assert_ledger_consistent()


async def test_admin_custody_monitor(client: AsyncClient, admin: dict):
    r = await client.get("/api/admin/treasury/custody", headers=admin["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert {"usdLiabilities", "rainBalance", "yellowcard", "collateralRatio", "logs"} <= set(body)
    from app.governance import danger

    assert danger.is_dangerous("POST", "/treasury/rebalance", None)  # moves money: danger code + reason
    assert danger.is_dangerous("POST", "/treasury/rebalance/{log_id}/complete", None)


def _unused():  # keep imports used by type checkers
    return IssuedCard, issuers


async def test_portfolio_combines_ib_and_lb(client: AsyncClient):
    await _no_market_mids()
    await _rate("ZAR", "USD", "0.050000", "2")
    u = await _routed(client, ib="10.00", lb="200.00")
    r = await client.get("/api/wallets/portfolio", headers=u["headers"])
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["ib"]["balance"] == "10.00" and p["lb"]["currency"] == "ZAR"
    assert p["totalUsd"] == "20.00" and p["totalLocal"] == "400.00"
