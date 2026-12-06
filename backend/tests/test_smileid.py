"""Identity verification through Smile ID (app.kyc.smile). Smile's API is replaced by a fake; the session, the
token binding, the signed webhook, the server-to-server confirmation and the decisions are ours and run for real."""
import json
import uuid

import pytest
from httpx import AsyncClient

from app.core.config import get_settings
from app.db.base import get_session_factory
from app.integrations import smileid
from app.models.kyc import KycSubmission


def new_job() -> str:
    return "job_" + uuid.uuid4().hex[:26]


@pytest.fixture
def smile(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "kyc_provider", "smileid")
    monkeypatch.setattr(s, "smile_id_partner_id", "1234")
    monkeypatch.setattr(s, "smile_id_api_key", "smile-key")
    monkeypatch.setattr(s, "smile_id_sandbox", True)
    fake = {"tokens": [], "status": {}}

    async def token(self, *, product, user_id, partner_params, payload):
        fake["tokens"].append({"product": product, "user_id": user_id, "partner_params": partner_params,
                               "payload": payload})
        return "tok-123"

    async def status(self, job_id):
        return {"status": fake["status"].get(job_id, "processing"), "job_id": job_id}

    monkeypatch.setattr(smileid.Client, "token", token)
    monkeypatch.setattr(smileid.Client, "status", status)
    return fake


def _signed(ts: str = "2026-12-06T10:00:00Z", key: str = "smile-key") -> dict:
    return {"Response-Signature": smileid.signature(key, "1234", ts), "Response-Timestamp": ts}


async def _start(client: AsyncClient, u: dict) -> tuple[str, dict]:
    r = await client.post("/api/kyc/smile/start", json={"fullName": "Thandi Nkosi", "documentType": "national_id",
                                                         "documentNumber": "8001015800089", "consent": True},
                          headers=u["headers"])
    assert r.status_code == 200, r.text
    session = r.json()["sessionId"]
    assert r.json()["url"].endswith(f"/verify/{session}") and r.json()["product"] == "biometric_kyc"
    cfg = (await client.get(f"/api/public/kyc/smile/{session}")).json()
    return session, cfg


async def _submitted(client: AsyncClient, session: str, job: str) -> None:
    r = await client.post(f"/api/public/kyc/smile/{session}/submitted", json={"jobId": job})
    assert r.status_code == 200, r.text


async def _hook(client: AsyncClient, cfg: dict, status: str, job: str, headers: dict | None = None):
    body = {"status": status, "reason": None if status == "clear" else "document_unreadable", "job_id": job,
            "partner_params": cfg["partnerParams"], "product": cfg["product"],
            "image_links": {"selfie_image": "https://files.smileid.example/selfie.jpg"}}
    return await client.post("/api/webhooks/smileid", content=json.dumps(body),
                             headers={"Content-Type": "application/json", **(headers or _signed())})


async def test_options_and_manual_path_closed_when_smile_is_the_verifier(client: AsyncClient, user: dict, smile):
    opts = (await client.get("/api/kyc/options", headers=user["headers"])).json()
    assert opts["method"] == "smileid" and opts["consent"]["text"]
    r = await client.post("/api/kyc/submit", json={"fullName": "A B", "documentType": "passport",
                                                   "documentNumber": "P1"}, headers=user["headers"])
    assert r.status_code == 409


async def test_consent_is_required(client: AsyncClient, user: dict, smile):
    r = await client.post("/api/kyc/smile/start", json={"fullName": "Thandi Nkosi", "documentType": "national_id",
                                                         "documentNumber": "8001015800089"}, headers=user["headers"])
    assert r.status_code == 400 and "agree" in r.json()["error"]


async def test_token_is_bound_to_the_customer_and_id_number(client: AsyncClient, user: dict, smile):
    _, cfg = await _start(client, user)
    assert cfg["token"] == "tok-123" and cfg["environment"] == "sandbox"
    sent = smile["tokens"][-1]
    assert sent["product"] == "biometric_kyc" and sent["user_id"] == user["user"]["id"]
    assert sent["payload"]["id_number"] == "8001015800089" and sent["payload"]["id_type"] == "NATIONAL_ID"
    assert sent["payload"]["country"] == "ZA" and sent["payload"]["callback_url"].endswith("/api/webhooks/smileid")
    assert cfg["partnerParams"]["submission_id"] == sent["partner_params"]["submission_id"]


async def test_clear_verdict_confirmed_by_the_api_approves_once(client: AsyncClient, user: dict, smile):
    session, cfg = await _start(client, user)
    job = new_job()
    await _submitted(client, session, job)
    assert (await client.get("/api/kyc/status", headers=user["headers"])).json()["kycStatus"] == "pending"
    # The page link is single-use once submitted.
    assert (await client.get(f"/api/public/kyc/smile/{session}")).status_code == 404

    assert (await _hook(client, cfg, "clear", job, headers={"Response-Signature": "forged",
                                                       "Response-Timestamp": "x"})).status_code == 401
    smile["status"][job] = "clear"
    r = await _hook(client, cfg, "clear", job)
    assert r.status_code == 200 and r.json()["result"] == "approved", r.text
    assert (await client.get("/api/kyc/status", headers=user["headers"])).json()["kycStatus"] == "approved"
    assert (await _hook(client, cfg, "clear", job)).json()["result"] == "ignored"  # at-least-once delivery
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(cfg["partnerParams"]["submission_id"]))
        assert sub.decided_by == "smileid" and sub.provider_job_id == job
        assert "image_links" not in (sub.provider_result or {})  # signed links aren't kept


async def test_a_webhook_verdict_the_api_doesnt_confirm_doesnt_count(client: AsyncClient, user: dict, smile):
    session, cfg = await _start(client, user)
    job = new_job()
    await _submitted(client, session, job)
    smile["status"][job] = "block"  # the webhook body says clear, Smile's API says block
    assert (await _hook(client, cfg, "clear", job)).json()["result"] == "rejected"
    status = (await client.get("/api/kyc/status", headers=user["headers"])).json()
    assert status["kycStatus"] == "rejected" and "couldn't verify" in status["kycRejectionReason"]


async def test_attention_goes_to_the_compliance_queue(client: AsyncClient, admin: dict, user: dict, smile):
    session, cfg = await _start(client, user)
    job = new_job()
    await _submitted(client, session, job)
    assert (await _hook(client, cfg, "attention", job)).json()["result"] == "review"
    rows = (await client.get("/api/admin/kyc", headers=admin["headers"])).json()["kyc"]
    row = next(x for x in rows if x["userId"] == user["user"]["id"])
    assert row["status"] == "pending" and row["method"] == "smileid" and row["providerStatus"] == "attention"
    assert "attention" in row["reviewReason"]
    # A person decides; the decision is recorded against the submission.
    r = await client.post(f"/api/admin/kyc/{user['user']['id']}/approve", headers=admin["headers"])
    assert r.status_code == 200
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(cfg["partnerParams"]["submission_id"]))
        assert sub.status == "approved" and sub.decided_by not in (None, "smileid")


async def test_production_never_uses_the_sandbox(monkeypatch, smile):
    from app.kyc import smile as smile_flow

    assert smile_flow.mode() == "smileid"
    monkeypatch.setattr(get_settings(), "env", "production")
    assert smile_flow.mode() == "off"


def test_webhook_signature_accepts_any_active_key(monkeypatch, smile):
    monkeypatch.setattr(get_settings(), "smile_id_api_key", "old-key, smile-key")
    h = _signed()
    assert smileid.verify_webhook(h["Response-Signature"], h["Response-Timestamp"])
    assert not smileid.verify_webhook(_signed(key="nope")["Response-Signature"], h["Response-Timestamp"])


async def test_a_job_id_already_used_elsewhere_is_ignored(client: AsyncClient, user: dict, other_user: dict, smile):
    s1, _ = await _start(client, user)
    job = new_job()
    await _submitted(client, s1, job)
    s2, cfg2 = await _start(client, other_user)
    await _submitted(client, s2, job)  # a tampered page reports the first customer's job
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(cfg2["partnerParams"]["submission_id"]))
        assert sub.provider_job_id is None and sub.status == "pending"
