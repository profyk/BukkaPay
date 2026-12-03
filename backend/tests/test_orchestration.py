"""Provider capability registry: code + contract + environment must all agree before routing."""
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.base import get_session_factory
from app.models.platform import PaymentProvider, ProviderCountry
from app.orchestration import registry

pytestmark = pytest.mark.asyncio


def test_registry_is_honest_about_the_code():
    assert registry.implementation("yellowcard", "payout_bank") == registry.IMPLEMENTED
    assert registry.implementation("rain", "card_issuing") == registry.IMPLEMENTED
    assert registry.implementation("zim_momo", "collect_mobile_money") == registry.NOT_IMPLEMENTED
    assert registry.implementation("zim_momo", "payout_mobile_money") == registry.MOCK_ONLY
    assert registry.implementation("stitch", "collect_bank") == registry.NOT_IMPLEMENTED  # retired
    assert registry.implementation("unknown-psp", "payout_bank") == registry.NOT_IMPLEMENTED


async def test_eligible_needs_a_live_contract(client: AsyncClient):
    async with get_session_factory()() as db:
        assert await registry.eligible(db, capability="payout_mobile_money", country="ZW", currency="USD") == []
        provider = PaymentProvider(code="zim_momo", name="Zimbabwe PSP (test)", provider_type="psp", country_code="ZW",
                                   currencies=["USD"], methods=["mobile_money"], mode="sandbox", status="active",
                                   webhook_status="not_configured", limits={})
        db.add(provider)
        await db.flush()
        cov = ProviderCountry(provider_id=provider.id, country_code="ZW", capabilities=["payout_mobile_money"],
                              currencies=["USD"], status="sandbox")
        db.add(cov)
        await db.flush()
        assert await registry.eligible(db, capability="payout_mobile_money", country="ZW") == []  # not live
        cov.status = "live"
        await db.flush()
        routes = await registry.eligible(db, capability="payout_mobile_money", country="zw", currency="USD")
        assert [r.provider for r in routes] == ["zim_momo"]  # mock-only is allowed outside production
        assert await registry.eligible(db, capability="payout_mobile_money", country="ZW", currency="ZWG") == []
        assert await registry.eligible(db, capability="collect_mobile_money", country="ZW") == []  # not implemented
        await db.rollback()


async def test_admin_capability_matrix(client: AsyncClient, admin: dict):
    r = await client.get("/api/admin/providers/capabilities", headers=admin["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert "payout_bank" in body["capabilities"]
    for p in body["providers"]:
        for cred in p["credentials"]:
            assert set(cred) == {"name", "present"}  # never a secret value
    async with get_session_factory()() as db:
        assert (await db.execute(select(PaymentProvider))).scalars().first() is not None
