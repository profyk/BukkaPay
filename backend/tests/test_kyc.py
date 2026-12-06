import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

# Identity verification takes photos of the document and a live selfie. Tests run without file storage, where the
# upload endpoint returns inline images (accepted outside production only).
IMG = "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQ=="
PHOTOS = {"documentFrontUrl": IMG, "documentBackUrl": IMG, "photoUrl": IMG}
PASSPORT_PHOTOS = {"documentFrontUrl": IMG, "photoUrl": IMG}


async def test_kyc_status_starts_not_submitted(client: AsyncClient, user: dict):
    r = await client.get("/api/kyc/status", headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["kycStatus"] == "not_submitted"


async def test_kyc_submit_happy_path(client: AsyncClient, user: dict):
    r = await client.post("/api/kyc/submit", json={
        "fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089", **PHOTOS,
    }, headers=user["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kycStatus"] == "pending"
    assert body["kycDocumentType"] == "national_id"
    assert body["kycDocumentNumber"] == "8001015800089"

    r = await client.get("/api/kyc/status", headers=user["headers"])
    assert r.json()["kycStatus"] == "pending"


async def test_kyc_submit_rejects_unknown_document_type(client: AsyncClient, user: dict):
    r = await client.post("/api/kyc/submit", json={
        "fullName": "Test User", "documentType": "made_up", "documentNumber": "123",
    }, headers=user["headers"])
    assert r.status_code == 400


async def test_new_user_does_not_appear_in_admin_kyc_queue(client: AsyncClient, admin: dict, user: dict):
    r = await client.get("/api/admin/kyc", headers=admin["headers"])
    assert r.status_code == 200, r.text
    assert not any(row["userId"] == user["user"]["id"] for row in r.json()["kyc"])


async def test_admin_kyc_approve_flow(client: AsyncClient, admin: dict, user: dict):
    await client.post("/api/kyc/submit", json={
        "fullName": "Real Name", "documentType": "passport", "documentNumber": "P1234567", **PASSPORT_PHOTOS,
    }, headers=user["headers"])

    r = await client.get("/api/admin/kyc", headers=admin["headers"])
    row = next(row for row in r.json()["kyc"] if row["userId"] == user["user"]["id"])
    assert row["status"] == "pending"
    assert row["fullName"] == "Real Name"
    assert row["documentType"] == "passport"

    r = await client.post(f"/api/admin/kyc/{user['user']['id']}/approve", headers=admin["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["user"]["verified"] is True

    r = await client.get("/api/kyc/status", headers=user["headers"])
    assert r.json()["kycStatus"] == "approved"


async def test_admin_kyc_reject_then_resubmit(client: AsyncClient, admin: dict, user: dict):
    await client.post("/api/kyc/submit", json={
        "fullName": "Blurry Doc", "documentType": "passport", "documentNumber": "A09876543", **PASSPORT_PHOTOS,
    }, headers=user["headers"])

    r = await client.get("/api/admin/kyc", headers=admin["headers"])
    next(row for row in r.json()["kyc"] if row["userId"] == user["user"]["id"])

    r = await client.post(
        f"/api/admin/kyc/{user['user']['id']}/reject", json={"reason": "Document is blurry"},
        headers=admin["headers"],
    )
    assert r.status_code == 200, r.text

    r = await client.get("/api/kyc/status", headers=user["headers"])
    body = r.json()
    assert body["kycStatus"] == "rejected"
    assert body["kycRejectionReason"] == "Document is blurry"

    # Resubmission clears the rejection and goes back to pending.
    r = await client.post("/api/kyc/submit", json={
        "fullName": "Clear Doc", "documentType": "passport", "documentNumber": "A09876543", **PASSPORT_PHOTOS,
    }, headers=user["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kycStatus"] == "pending"
    assert body["kycRejectionReason"] is None


async def test_cannot_resubmit_after_approval(client: AsyncClient, admin: dict, user: dict):
    await client.post("/api/kyc/submit", json={
        "fullName": "Approved User", "documentType": "national_id", "documentNumber": "9001015009086", **PHOTOS,
    }, headers=user["headers"])
    await client.post(f"/api/admin/kyc/{user['user']['id']}/approve", headers=admin["headers"])

    r = await client.post("/api/kyc/submit", json={
        "fullName": "Approved User", "documentType": "national_id", "documentNumber": "9001015009086", **PHOTOS,
    }, headers=user["headers"])
    assert r.status_code == 400
    assert "already verified" in r.json()["error"].lower()



async def test_south_african_residents_need_a_real_sa_id(client: AsyncClient, user: dict):
    """Strict onboarding: a made-up ID number, an under-18 ID or a driver's licence is refused."""
    for doc_type, number, reason in (("national_id", "1234567890123", "valid"),
                                     ("national_id", "9013325009081", "date"),
                                     ("national_id", "2001015009083", "18"),
                                     ("driver_license", "DL999", "South African ID")):
        r = await client.post("/api/kyc/submit", json={"fullName": "Test User", "documentType": doc_type,
                                                        "documentNumber": number}, headers=user["headers"])
        assert r.status_code == 400, (doc_type, number, r.text)
        assert reason.lower() in r.json()["error"].lower(), r.json()


async def test_kyc_needs_document_photos_and_a_selfie(client: AsyncClient, user: dict):
    base = {"fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089"}
    for missing, said in (("documentFrontUrl", "front"), ("documentBackUrl", "back"), ("photoUrl", "selfie")):
        body = {**base, **{k: v for k, v in PHOTOS.items() if k != missing}}
        r = await client.post("/api/kyc/submit", json=body, headers=user["headers"])
        assert r.status_code == 400 and said in r.json()["error"].lower(), r.text
    assert (await client.get("/api/kyc/status", headers=user["headers"])).json()["kycStatus"] == "not_submitted"


async def test_kyc_photos_must_be_the_customers_own_uploads(client: AsyncClient, user: dict, other_user: dict):
    theirs = f"storage://documents/kyc/{other_user['user']['id']}/abc.jpg"
    body = {"fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089",
            **PHOTOS, "documentFrontUrl": theirs}
    r = await client.post("/api/kyc/submit", json=body, headers=user["headers"])
    assert r.status_code == 400 and "take it again" in r.json()["error"], r.text
    r = await client.post("/api/kyc/submit", json={**body, "documentFrontUrl": "https://evil.example/id.jpg"},
                          headers=user["headers"])
    assert r.status_code == 400


async def test_passport_needs_only_its_photo_page_and_admin_sees_the_photos(client: AsyncClient, admin: dict,
                                                                           user: dict):
    r = await client.post("/api/kyc/submit", json={"fullName": "Real Name", "documentType": "passport",
                                                   "documentNumber": "P7654321", **PASSPORT_PHOTOS},
                          headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["kycDocumentPhotos"] is True
    rows = (await client.get("/api/admin/kyc", headers=admin["headers"])).json()["kyc"]
    row = next(x for x in rows if x["userId"] == user["user"]["id"])
    assert row["documentFrontUrl"] == IMG and row["selfieUrl"] == IMG and row["documentBackUrl"] is None
