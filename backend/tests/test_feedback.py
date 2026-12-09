"""Customers and merchants rate the app and send ideas, bugs and complaints; we ask rarely and at good moments; happy
ratings are pointed to the app stores; the admin inbox shows the averages and NPS, and replies reach the person."""
import uuid
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy import select, text

from app.db.base import get_session_factory
from app.models.notification import Notification
from tests.conftest import signup_business
from tests.test_network import signup


async def _age(u: dict, days: int) -> None:
    async with get_session_factory()() as db:
        await db.execute(text("UPDATE users SET created_at = :t WHERE id = :i"),
                         {"t": datetime.now(UTC) - timedelta(days=days), "i": uuid.UUID(u["user"]["id"])})
        await db.commit()


async def test_prompt_rules(client: AsyncClient):
    u = await signup(client)
    ask = lambda trigger: client.get("/api/feedback/prompt", params={"trigger": trigger}, headers=u["headers"])  # noqa: E731
    assert (await ask("after_payment")).json() == {"prompt": False, "reason": "too_new"}
    await _age(u, 10)
    assert (await ask("random_screen")).json()["prompt"] is False
    assert (await ask("after_payment")).json()["prompt"] is True
    assert (await ask("after_payment")).json()["reason"] == "recently_asked"  # not twice in 30 days
    r = await client.post("/api/feedback", json={"rating": 5, "nps": 10, "message": "Love it"}, headers=u["headers"])
    assert r.status_code == 201 and r.json()["storeReview"] is True
    assert (await ask("manual")).json()["reason"] == "recently_answered"


async def test_low_rating_is_not_sent_to_the_store_and_dismissals_stop_prompts(client: AsyncClient):
    u = await signup(client)
    await _age(u, 10)
    r = await client.post("/api/feedback", json={"rating": 2, "message": "Top-ups are slow"}, headers=u["headers"])
    assert r.status_code == 201 and r.json()["storeReview"] is False
    v = await signup(client)
    await _age(v, 10)
    for _ in range(3):
        assert (await client.post("/api/feedback/prompt/dismiss", headers=v["headers"])).status_code == 200
    r = await client.get("/api/feedback/prompt", params={"trigger": "manual"}, headers=v["headers"])
    assert r.json()["reason"] == "dismissed"


async def test_validation(client: AsyncClient):
    u = await signup(client)
    for bad in ({"rating": 6}, {"kind": "rating"}, {"nps": 11}, {"kind": "idea"}, {"kind": "spam", "message": "x"},
                {"rating": 4, "source": "elsewhere"}):
        assert (await client.post("/api/feedback", json=bad, headers=u["headers"])).status_code == 400, bad


async def test_merchant_feedback_and_admin_inbox_with_reply(client: AsyncClient, admin: dict):
    owner = await signup_business(client, "Feedback Shop")
    mid = (await client.post("/api/merchants", json={"businessName": "Feedback Shop", "businessType": "retail"},
                             headers=owner["headers"])).json()["id"]
    r = await client.post(f"/api/merchants/{mid}/feedback", json={"kind": "idea", "message": "Let me export to Sage"},
                          headers=owner["headers"])
    assert r.status_code == 201
    stranger = await signup(client)
    assert (await client.post(f"/api/merchants/{mid}/feedback", json={"kind": "idea", "message": "x"},
                              headers=stranger["headers"])).status_code in (403, 404)
    for score in (10, 9, 3):
        await client.post("/api/feedback", json={"nps": score}, headers=(await signup(client))["headers"])

    inbox = (await client.get("/api/admin/feedback", headers=admin["headers"])).json()
    assert inbox["summary"]["npsResponses"] >= 3 and inbox["summary"]["nps"] is not None
    item = next(i for i in inbox["items"] if i["message"] == "Let me export to Sage")
    assert item["source"] == "merchant_web" and item["merchantId"] == mid
    r = await client.patch(f"/api/admin/feedback/{item['id']}", headers=admin["headers"],
                           json={"status": "planned", "tags": ["Accounting", "export"], "reply": "On our roadmap for Q1!"})
    assert r.status_code == 200 and r.json()["status"] == "planned" and r.json()["tags"] == ["accounting", "export"]
    async with get_session_factory()() as db:
        n = (await db.execute(select(Notification).where(Notification.user_id == uuid.UUID(owner["user"]["id"]),
                                                         Notification.related_type == "feedback"))).scalars().all()
        assert n and n[0].message == "On our roadmap for Q1!"
    mine = (await client.get("/api/feedback/mine", headers=owner["headers"])).json()
    assert mine[0]["reply"] == "On our roadmap for Q1!" and "adminNote" not in mine[0]
