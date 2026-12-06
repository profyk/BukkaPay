"""FICA / POPIA rules for identity-verification records (app.kyc.records, app.db.kyc_guard)."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.base import get_session_factory
from app.kyc import records
from app.models.kyc import KycDocument, KycSubmission
from tests.conftest import TEST_PIN
from tests.test_kyc import photos, upload


async def _submit(client: AsyncClient, u: dict) -> str:
    r = await client.post("/api/kyc/submit", json={"fullName": "Thandi Nkosi", "documentType": "national_id",
                                                   "documentNumber": "8001015800089", **(await photos(client, u))},
                          headers=u["headers"])
    assert r.status_code == 200, r.text
    async with get_session_factory()() as db:
        sub = await records.latest(db, uuid.UUID(u["user"]["id"]))
        assert sub is not None
        return str(sub.id)


async def test_submission_records_consent_and_encrypts_the_id_number(client: AsyncClient, user: dict):
    sid = await _submit(client, user)
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(sid))
        assert sub.consent_version == records.CONSENT_VERSION and sub.consent_at is not None
        assert sub.document_number_enc.startswith("enc:v1:") and records.document_number(sub) == "8001015800089"
        docs = await records.documents_of(db, sub.id)
        assert sorted(d.kind for d in docs) == ["document_back", "document_front", "selfie"]
        assert all(len(d.sha256) == 64 and d.size_bytes > 0 for d in docs)
    mine = (await client.get("/api/kyc/records", headers=user["headers"])).json()
    assert mine["records"][0]["documentNumber"] == "••••0089" and mine["retentionYears"] == 5
    assert mine["consent"]["version"] == records.CONSENT_VERSION


async def test_resubmission_keeps_the_earlier_attempt(client: AsyncClient, admin: dict, user: dict):
    first = await _submit(client, user)
    await client.post(f"/api/admin/kyc/{user['user']['id']}/reject", json={"reason": "Blurry"}, headers=admin["headers"])
    second = await _submit(client, user)
    async with get_session_factory()() as db:
        a, b = await db.get(KycSubmission, uuid.UUID(first)), await db.get(KycSubmission, uuid.UUID(second))
        assert a.status == "rejected" and a.decision_reason == "Blurry" and a.decided_by
        assert b.status == "pending"


async def test_closing_the_account_starts_the_five_year_retention(client: AsyncClient, user: dict):
    sid = await _submit(client, user)
    r = await client.post("/api/account/close", json={"pin": TEST_PIN, "confirm": "DELETE"}, headers=user["headers"])
    assert r.status_code == 200, r.text
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(sid))
        assert sub.retain_until is not None and sub.status == "expired"
        assert sub.retain_until - datetime.now(UTC) > timedelta(days=365 * 5 - 2)
        # Nothing is destroyed while the retention period runs.
        assert (await records.purge_expired(db))["submissions"] == 0


async def _age(sid: str, years: int = 6) -> None:
    """Pretend the relationship ended `years` ago (retain_until in the past)."""
    async with get_session_factory()() as db:
        await records.start_retention(db, (await db.get(KycSubmission, uuid.UUID(sid))).user_id,
                                      datetime.now(UTC) - timedelta(days=365 * years))
        await db.commit()


async def test_after_retention_images_are_destroyed_and_the_record_redacted(client: AsyncClient, user: dict):
    sid = await _submit(client, user)
    await _age(sid)
    async with get_session_factory()() as db:
        done = await records.purge_expired(db)
        assert done["submissions"] >= 1 and done["errors"] == 0
    async with get_session_factory()() as db:
        sub = await db.get(KycSubmission, uuid.UUID(sid))
        assert sub.purged_at and sub.document_number_enc is None and sub.full_name is None
        assert sub.status  # the de-identified tombstone stays
        docs = await records.documents_of(db, sub.id)
        assert docs and all(d.purged_at and d.storage_ref is None for d in docs)


async def test_legal_hold_stops_destruction(client: AsyncClient, admin: dict, user: dict):
    sid = await _submit(client, user)
    await _age(sid)
    r = await client.post(f"/api/admin/kyc/submissions/{sid}/legal-hold", json={"hold": True, "reason": ""},
                          headers=admin["headers"])
    assert r.status_code == 400  # a reason is required
    r = await client.post(f"/api/admin/kyc/submissions/{sid}/legal-hold",
                          json={"hold": True, "reason": "FIC request 2026/123"}, headers=admin["headers"])
    assert r.status_code == 200 and r.json()["legalHold"] is True, r.text
    async with get_session_factory()() as db:
        await records.purge_expired(db)
    async with get_session_factory()() as db:
        assert (await db.get(KycSubmission, uuid.UUID(sid))).purged_at is None
    log = (await client.get(f"/api/admin/kyc/{user['user']['id']}/access-log", headers=admin["headers"])).json()
    assert any(e["action"] == "legal_hold_on" and "FIC" in e["reason"] for e in log)


async def test_unsubmitted_uploads_are_destroyed_after_the_orphan_period(client: AsyncClient, user: dict):
    ref = await upload(client, user["headers"], "/9j/4AAQSkZJRgABAgAA")
    async with get_session_factory()() as db:
        doc = (await db.execute(select(KycDocument).where(KycDocument.storage_ref == ref,
                                                          KycDocument.user_id == uuid.UUID(user["user"]["id"])))
               ).scalars().first()
        doc.created_at = datetime.now(UTC) - timedelta(days=31)
        await db.commit()
        doc_id = doc.id
    async with get_session_factory()() as db:
        assert (await records.purge_expired(db))["orphans"] >= 1
    async with get_session_factory()() as db:
        assert (await db.get(KycDocument, doc_id)).purged_at is not None


async def _sql_fails(sql: str, **params) -> str:
    async with get_session_factory()() as db:
        with pytest.raises(DBAPIError) as e:
            await db.execute(text(sql), params)
            await db.commit()
        await db.rollback()
    return str(e.value)


async def test_database_refuses_deletes_and_early_destruction(client: AsyncClient, user: dict):
    sid = await _submit(client, user)
    assert "cannot be deleted" in await _sql_fails("DELETE FROM kyc_submissions WHERE id = :i", i=sid)
    assert "cannot be deleted" in await _sql_fails("DELETE FROM kyc_documents WHERE submission_id = :i", i=sid)
    assert "Retention period not over" in await _sql_fails(
        "UPDATE kyc_submissions SET purged_at = now() WHERE id = :i", i=sid)
    assert "cannot be destroyed yet" in await _sql_fails(
        "UPDATE kyc_documents SET purged_at = now(), storage_ref = NULL WHERE submission_id = :i", i=sid)
    assert "cannot be rewritten" in await _sql_fails(
        "UPDATE kyc_documents SET sha256 = repeat('0', 64) WHERE submission_id = :i", i=sid)
    await _age(sid)
    assert "extended, not shortened" in await _sql_fails(
        "UPDATE kyc_submissions SET retain_until = retain_until - interval '1 day' WHERE id = :i", i=sid)


async def test_access_log_is_append_only(client: AsyncClient, admin: dict, user: dict):
    await _submit(client, user)
    rows = (await client.get("/api/admin/kyc", headers=admin["headers"])).json()["kyc"]
    doc = next(x for x in rows if x["userId"] == user["user"]["id"])["documents"][0]
    assert (await client.post(f"/api/admin/kyc/documents/{doc['id']}/view", json={},
                              headers=admin["headers"])).status_code == 200
    assert "append-only" in await _sql_fails("UPDATE kyc_access_log SET reason = 'x' WHERE user_id = :u",
                                             u=user["user"]["id"])
    assert "append-only" in await _sql_fails("DELETE FROM kyc_access_log WHERE user_id = :u", u=user["user"]["id"])
