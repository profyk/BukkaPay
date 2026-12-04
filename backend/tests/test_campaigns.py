"""Contribution campaigns: any-amount contributions through the campaign's payment link, straight into the
organiser's wallet less BukkaPay's contribution fee; public view shows where the money lands and the end date;
closing, expiry and admin suspension stop contributions; admin reporting."""
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.db.base import get_session_factory
from app.models.contribution import ContributionGroup
from tests.conftest import TEST_PIN
from tests.test_commerce import _balance, _card, _fee_rule

pytestmark = pytest.mark.asyncio


async def _campaign(client, organiser, currency, **extra) -> dict:
    body = {"title": "Funeral of our father", "campaignType": "funeral", "currency": currency,
            "endDate": (datetime.now(UTC) + timedelta(days=14)).isoformat(),
            "beneficiaryNote": "For the Moyo family", "target": "500.00", **extra}
    r = await client.post("/api/campaigns", json=body, headers=organiser["headers"])
    assert r.status_code == 201, r.text
    return r.json()


async def test_wallet_contribution_lands_in_organiser_wallet_less_fee(client: AsyncClient, other_user: dict,
                                                                      funded_user: dict):
    org_card = await _card(client, other_user)
    await _fee_rule("contribution", org_card["currency"], "3")
    c = await _campaign(client, other_user, org_card["currency"])
    assert c["shareUrl"].endswith(c["linkId"]) and c["endsAt"]

    # Anyone with the link sees who gets the money, where it lands, the fee and the end date.
    pub = (await client.get(f"/api/payment-links/{c['linkId']}")).json()["campaign"]
    assert pub["open"] and pub["typeLabel"] == "Funeral" and pub["endsAt"]
    assert "BukkaPay wallet" in pub["destination"] and pub["feePercent"] == "3.00"

    payer_card = await _card(client, funded_user)
    assert payer_card["currency"] == org_card["currency"]
    before = await _balance(client, other_user, org_card["id"])
    for amount in ("17.35", "100.00"):  # any amount
        r = await client.post(f"/api/payment-links/{c['linkId']}/pay-wallet", json={"pin": TEST_PIN, "amount": amount},
                              headers=funded_user["headers"])
        assert r.status_code == 200, r.text
    after = await _balance(client, other_user, org_card["id"])
    # 3% kept: 0.52 + 3.00
    assert after - before == Decimal("117.35") - Decimal("3.52")

    mine = (await client.get(f"/api/campaigns/{c['id']}", headers=other_user["headers"])).json()
    assert mine["raisedTotal"] == "117.35" and mine["contributors"] == 2
    assert {x["net"] for x in mine["contributionsList"]} == {"16.83", "97.00"}
    # Campaign links stay out of the ordinary payment-links list and can't be deleted there.
    links = (await client.get("/api/payment-links", headers=other_user["headers"])).json()
    assert c["linkId"] not in {x["id"] for x in links}
    assert (await client.delete(f"/api/payment-links/{c['linkId']}", headers=other_user["headers"])).status_code == 409
    # Not the organiser: 404.
    assert (await client.get(f"/api/campaigns/{c['id']}", headers=funded_user["headers"])).status_code == 404


async def test_non_users_pay_by_card_and_closed_or_expired_campaigns_refuse(client: AsyncClient, other_user: dict,
                                                                            funded_user: dict):
    org_card = await _card(client, other_user)
    c = await _campaign(client, other_user, org_card["currency"])
    before = await _balance(client, other_user, org_card["id"])
    r = await client.post(f"/api/payment-links/{c['linkId']}/checkout",
                          json={"amount": "25.00", "payerName": "Guest Giver"})
    assert r.status_code == 201, r.text
    s = await client.post(f"/api/dev/payment-links/checkout/{r.json()['reference']}/simulate?paid=true")
    assert s.status_code == 200, s.text
    assert await _balance(client, other_user, org_card["id"]) > before
    pub = (await client.get(f"/api/payment-links/{c['linkId']}")).json()["campaign"]
    assert pub["contributors"] == 1 and pub["recent"][0]["name"] == "Guest"

    # Expired: the link refuses.
    async with get_session_factory()() as db:
        await db.execute(update(ContributionGroup).where(ContributionGroup.id == uuid.UUID(c["id"]))
                         .values(end_date=datetime.now(UTC) - timedelta(minutes=1)))
        await db.commit()
    r = await client.post(f"/api/payment-links/{c['linkId']}/pay-wallet", json={"pin": TEST_PIN, "amount": "5.00"},
                          headers=funded_user["headers"])
    assert r.status_code == 409, r.text

    # Closed by the organiser: the link is cancelled.
    c2 = await _campaign(client, other_user, org_card["currency"], title="Church building fund", campaignType="church")
    assert (await client.post(f"/api/campaigns/{c2['id']}/close", headers=other_user["headers"])).status_code == 200
    r = await client.post(f"/api/payment-links/{c2['linkId']}/pay-wallet", json={"pin": TEST_PIN, "amount": "5.00"},
                          headers=funded_user["headers"])
    assert r.status_code in (400, 409, 410), r.text


async def test_validation(client: AsyncClient, other_user: dict):
    cur = (await _card(client, other_user))["currency"]
    h = other_user["headers"]
    bad = [
        {"campaignType": "lottery"},
        {"title": "x"},
        {"endDate": (datetime.now(UTC) + timedelta(days=400)).isoformat()},
        {"endDate": (datetime.now(UTC) - timedelta(days=1)).isoformat()},
        {"currency": "JPY"},
    ]
    for override in bad:
        body = {"title": "Wedding", "campaignType": "wedding", "currency": cur,
                "endDate": (datetime.now(UTC) + timedelta(days=5)).isoformat(), **override}
        assert (await client.post("/api/campaigns", json=body, headers=h)).status_code == 400, override


async def test_admin_report_and_suspend(client: AsyncClient, admin: dict, other_user: dict, funded_user: dict):
    cur = (await _card(client, other_user))["currency"]
    c = await _campaign(client, other_user, cur, title="School trip fund", campaignType="education")
    await client.post(f"/api/payment-links/{c['linkId']}/pay-wallet", json={"pin": TEST_PIN, "amount": "40.00"},
                      headers=funded_user["headers"])
    rep = (await client.get("/api/admin/contributions", headers=admin["headers"])).json()
    row = next(i for i in rep["items"] if i["id"] == c["id"])
    assert row["collected"] == "40.00" and row["shareUrl"].endswith(c["linkId"])
    assert any(t["currency"] == cur for t in rep["totals"])
    detail = (await client.get(f"/api/admin/contributions/{c['id']}", headers=admin["headers"])).json()
    assert len(detail["contributionsList"]) == 1

    from app.governance.danger import DANGEROUS

    assert ("POST", "/contributions/{campaign_id}/suspend") in DANGEROUS
    from app.contributions import campaigns

    async with get_session_factory()() as db:
        g = await db.get(ContributionGroup, uuid.UUID(c["id"]))
        await campaigns.close(db, g, by="admin", reason="Reported as a fake funeral")
        await db.commit()
    pub = (await client.get(f"/api/payment-links/{c['linkId']}")).json()["campaign"]
    assert pub["suspended"] and not pub["open"]
