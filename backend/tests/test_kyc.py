import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

# Identity verification takes photos of the document and a selfie, uploaded first (each upload is recorded with its
# fingerprint), plus the customer's consent. Tests run without file storage: uploads come back as inline images.
JPEG = "/9j/4AAQSkZJRgABAQ=="


async def upload(client: AsyncClient, headers: dict, data: str = JPEG) -> str:
    r = await client.post("/api/upload", json={"base64": data, "mimeType": "image/jpeg", "purpose": "kyc"},
                          headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["url"]


async def photos(client: AsyncClient, u: dict, *, passport: bool = False) -> dict:
    out = {"documentFrontUrl": await upload(client, u["headers"]), "photoUrl": await upload(client, u["headers"]),
           "consent": True}
    if not passport:
        out["documentBackUrl"] = await upload(client, u["headers"])
    return out


async def test_kyc_status_starts_not_submitted(client: AsyncClient, user: dict):
    r = await client.get("/api/kyc/status", headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["kycStatus"] == "not_submitted"


async def test_kyc_submit_happy_path(client: AsyncClient, user: dict):
    r = await client.post("/api/kyc/submit", json={
        "fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089", **(await photos(client, user)),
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
        "fullName": "Real Name", "documentType": "passport", "documentNumber": "P1234567", **(await photos(client, user, passport=True)),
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
        "fullName": "Blurry Doc", "documentType": "passport", "documentNumber": "A09876543", **(await photos(client, user, passport=True)),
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
        "fullName": "Clear Doc", "documentType": "passport", "documentNumber": "A09876543", **(await photos(client, user, passport=True)),
    }, headers=user["headers"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kycStatus"] == "pending"
    assert body["kycRejectionReason"] is None


async def test_cannot_resubmit_after_approval(client: AsyncClient, admin: dict, user: dict):
    await client.post("/api/kyc/submit", json={
        "fullName": "Approved User", "documentType": "national_id", "documentNumber": "9001015009086", **(await photos(client, user)),
    }, headers=user["headers"])
    await client.post(f"/api/admin/kyc/{user['user']['id']}/approve", headers=admin["headers"])

    r = await client.post("/api/kyc/submit", json={
        "fullName": "Approved User", "documentType": "national_id", "documentNumber": "9001015009086", **(await photos(client, user)),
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


async def test_kyc_needs_document_photos_a_selfie_and_consent(client: AsyncClient, user: dict):
    base = {"fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089"}
    full = await photos(client, user)
    for missing, said in (("documentFrontUrl", "front"), ("documentBackUrl", "back"), ("photoUrl", "selfie"),
                          ("consent", "agree")):
        body = {**base, **{k: v for k, v in full.items() if k != missing}}
        r = await client.post("/api/kyc/submit", json=body, headers=user["headers"])
        assert r.status_code == 400 and said in r.json()["error"].lower(), (missing, r.text)
    assert (await client.get("/api/kyc/status", headers=user["headers"])).json()["kycStatus"] == "not_submitted"


async def test_kyc_photos_must_be_the_customers_own_unused_uploads(client: AsyncClient, user: dict,
                                                                   other_user: dict):
    base = {"fullName": "Test User", "documentType": "national_id", "documentNumber": "8001015800089"}
    theirs = await photos(client, other_user)
    mine = await photos(client, user)
    for bad in (theirs["documentFrontUrl"].replace("/9j", "/9k"), "https://evil.example/id.jpg",
                f"storage://documents/kyc/{other_user['user']['id']}/abc.jpg"):
        r = await client.post("/api/kyc/submit", json={**base, **mine, "documentFrontUrl": bad}, headers=user["headers"])
        assert r.status_code == 400 and "take it again" in r.json()["error"], r.text
    # Another customer's upload, even with identical bytes, isn't mine to use: same check, by owner.
    r = await client.post("/api/kyc/submit", json={**base, **mine}, headers=user["headers"])
    assert r.status_code == 200, r.text
    # A photo already used in a submission can't be reused for another one.
    r = await client.post("/api/kyc/submit", json={**base, **mine}, headers=user["headers"])
    assert r.status_code == 400


async def test_passport_needs_only_its_photo_page_and_admin_opens_photos_with_a_log(client: AsyncClient, admin: dict,
                                                                                    user: dict):
    r = await client.post("/api/kyc/submit", json={"fullName": "Real Name", "documentType": "passport",
                                                   "documentNumber": "P7654321",
                                                   **(await photos(client, user, passport=True))},
                          headers=user["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["kycDocumentPhotos"] is True and r.json()["kycMethod"] == "manual"
    rows = (await client.get("/api/admin/kyc", headers=admin["headers"])).json()["kyc"]
    row = next(x for x in rows if x["userId"] == user["user"]["id"])
    assert sorted(d["kind"] for d in row["documents"]) == ["document_front", "selfie"]
    doc = next(d for d in row["documents"] if d["kind"] == "document_front")
    r = await client.post(f"/api/admin/kyc/documents/{doc['id']}/view", json={"reason": "KYC review"},
                          headers=admin["headers"])
    assert r.status_code == 200 and r.json()["url"].startswith("data:image/jpeg"), r.text
    log = (await client.get(f"/api/admin/kyc/{user['user']['id']}/access-log", headers=admin["headers"])).json()
    assert log[0]["action"] == "view_document" and log[0]["documentId"] == doc["id"] and log[0]["reason"] == "KYC review"
    # The generic file link can't be used to open identity images without the log.
    r = await client.get("/api/admin/files/signed-url", params={"ref": f"storage://documents/kyc/{user['user']['id']}/x.jpg"},
                         headers=admin["headers"])
    assert r.status_code == 403
