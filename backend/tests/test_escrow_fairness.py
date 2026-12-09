"""Escrow is fair to sellers too: proof of delivery gives the buyer 72 hours to confirm or dispute (then it releases),
buyers can pay deposits/milestones early, disputes after delivery need real evidence, the trade desk can split, and
buyers who keep losing disputes must attach documents. Every move balances in the ledger."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text

from app.db.base import get_session_factory
from app.trade import service as trade
from tests.conftest import TEST_PIN, approve_kyc
from tests.test_ledger import assert_ledger_consistent
from tests.test_trade import _balance, _invoice, _supplier, pay_invoice


@pytest_asyncio.fixture
async def user(user: dict) -> dict:
    """Supplier payments go through trade compliance, which needs a verified identity (Tier 1)."""
    return await approve_kyc(user)

pytestmark = pytest.mark.asyncio


async def _escrow(client, funded_user, owner, mid, price="400") -> str:
    inv = await _invoice(client, owner, mid, mode="escrow", qty="1", price=price)
    r = await pay_invoice(client, funded_user, inv["reference"], "escrow")
    assert r.status_code == 201, r.text
    return r.json()["escrowReference"]


async def test_delivery_proof_shortens_window_and_auto_releases(client: AsyncClient, funded_user: dict):
    owner, mid = await _supplier(client)
    ref = await _escrow(client, funded_user, owner, mid)
    base = f"/api/merchants/{mid}/escrows/{ref}"
    r = await client.post(f"{base}/delivery", headers=owner["headers"], json={"stage": "shipped", "tracking": "DHL123"})
    assert r.status_code == 200 and r.json()["shippedAt"]
    # Proof needs something real.
    assert (await client.post(f"{base}/delivery", headers=owner["headers"], json={"stage": "delivered"})).status_code == 400
    r = await client.post(f"{base}/delivery", headers=owner["headers"],
                          json={"stage": "delivered", "note": "Signed for by J. Moyo at the depot", "documentIds": ["doc-1"]})
    assert r.status_code == 200, r.text
    release_at = datetime.fromisoformat(r.json()["autoReleaseAt"])
    assert release_at <= datetime.now(UTC) + timedelta(hours=72, minutes=1)

    # A short "it's wrong" after proof isn't enough.
    r = await client.post(f"/api/trade/escrows/{ref}/dispute", headers=funded_user["headers"], json={"reason": "not happy"})
    assert r.status_code == 400

    # Buyer does nothing → released when the window passes.
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE escrow_contracts SET auto_release_at = now() - interval '1 minute' WHERE reference=:r"),
                         {"r": ref})
        await db.commit()
    async with get_session_factory()() as db:
        assert await trade.release_due(db) >= 1
        await db.commit()
    detail = (await client.get(base, headers=owner["headers"])).json()
    assert detail["status"] == "released" and detail["held"] == "0.00"
    assert [e["event"] for e in detail["events"]] == ["funded", "shipped", "delivered", "auto_released"]
    assert await _balance(f"merchant:{mid}:ZAR") == Decimal("396.00")
    await assert_ledger_consistent()


async def test_buyer_pays_a_deposit_then_the_rest(client: AsyncClient, funded_user: dict):
    owner, mid = await _supplier(client)
    ref = await _escrow(client, funded_user, owner, mid)
    url = f"/api/trade/escrows/{ref}/release-part"
    assert (await client.post(url, headers=funded_user["headers"], json={"amount": "120.00", "pin": "000000"})).status_code in (400, 401, 403)
    assert (await client.post(url, headers=funded_user["headers"], json={"amount": "400.00", "pin": TEST_PIN})).status_code == 400
    r = await client.post(url, headers=funded_user["headers"], json={"amount": "120.00", "pin": TEST_PIN, "note": "30% deposit"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "funded" and r.json()["held"] == "280.00" and r.json()["released"] == "120.00"
    assert await _balance(f"merchant:{mid}:ZAR") == Decimal("118.80")  # 120 − 1%
    r = await client.post(f"/api/trade/escrows/{ref}/confirm", headers=funded_user["headers"], json={"pin": TEST_PIN})
    assert r.status_code == 200 and r.json()["status"] == "released"
    assert await _balance(f"merchant:{mid}:ZAR") == Decimal("396.00")  # exactly the quoted fee overall
    await assert_ledger_consistent()


async def test_split_resolution_with_evidence(client: AsyncClient, funded_user: dict, admin: dict):
    owner, mid = await _supplier(client)
    ref = await _escrow(client, funded_user, owner, mid)
    r = await client.post(f"/api/trade/escrows/{ref}/dispute", headers=funded_user["headers"],
                          json={"reason": "2 of the 10 bags arrived torn and spoiled", "claimedRefund": "80.00",
                                "documentIds": ["photo-1"]})
    assert r.status_code == 200 and r.json()["claimedRefund"] == "80.00"
    r = await client.post(f"/api/merchants/{mid}/escrows/{ref}/evidence", headers=owner["headers"],
                          json={"note": "Bags left our warehouse sealed — loading photos", "documentIds": ["load-1"]})
    assert r.status_code == 200
    desk = (await client.get(f"/api/admin/trade/escrows/{ref}", headers=admin["headers"])).json()
    assert desk["buyerRecord"]["disputes"] == 1 and [e["event"] for e in desk["events"]][-1] == "evidence"
    bad = await client.post(f"/api/admin/trade/escrows/{ref}/resolve", headers=admin["headers"],
                            json={"outcome": "split", "sellerAmount": "400.00", "note": "Two bags damaged in transit"})
    assert bad.status_code == 400
    r = await client.post(f"/api/admin/trade/escrows/{ref}/resolve", headers=admin["headers"],
                          json={"outcome": "split", "sellerAmount": "320.00", "note": "Two bags damaged in transit"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "resolved" and len(r.json()["receipts"]) == 2
    assert await _balance(f"merchant:{mid}:ZAR") == Decimal("316.80")  # fee only on what the seller got
    assert r.json()["refunded"] == "80.00" and r.json()["held"] == "0.00"
    await assert_ledger_consistent()


async def test_buyers_who_keep_losing_disputes_must_attach_documents(client: AsyncClient, funded_user: dict, admin: dict):
    owner, mid = await _supplier(client)
    for _ in range(trade.ABUSE_LOST_DISPUTES):
        ref = await _escrow(client, funded_user, owner, mid, price="20")
        await client.post(f"/api/trade/escrows/{ref}/dispute", headers=funded_user["headers"],
                          json={"reason": "Says it never arrived at all"})
        r = await client.post(f"/api/admin/trade/escrows/{ref}/resolve", headers=admin["headers"],
                              json={"outcome": "release", "note": "Courier proof of delivery is clear"})
        assert r.status_code == 200, r.text
    ref = await _escrow(client, funded_user, owner, mid, price="20")
    r = await client.post(f"/api/trade/escrows/{ref}/dispute", headers=funded_user["headers"],
                          json={"reason": "Says it never arrived at all"})
    assert r.status_code == 400 and "Attach photos" in r.json()["error"]
    r = await client.post(f"/api/trade/escrows/{ref}/dispute", headers=funded_user["headers"],
                          json={"reason": "Says it never arrived at all", "documentIds": ["tracking-screenshot"]})
    assert r.status_code == 200
    desk = (await client.get(f"/api/admin/trade/escrows/{ref}", headers=admin["headers"])).json()
    assert desk["buyerRecord"]["flagged"] is True and desk["buyerRecord"]["lost"] == trade.ABUSE_LOST_DISPUTES
