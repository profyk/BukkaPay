"""Uploads (KYC / KYB documents, avatars, invoices): auth, type allow-list, real file contents, size cap."""
import base64

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode()
PDF = base64.b64encode(b"%PDF-1.7\n%test\n").decode()


async def test_upload_rules(client: AsyncClient, user: dict):
    h = user["headers"]
    assert (await client.post("/api/upload", json={"base64": PNG, "mimeType": "image/png"})).status_code == 401
    ok = await client.post("/api/upload", json={"base64": PNG, "mimeType": "image/png", "purpose": "kyc"}, headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json()["mimeType"] == "image/png"
    assert (await client.post("/api/upload", json={"base64": f"data:application/pdf;base64,{PDF}",
                                                   "mimeType": "application/pdf"}, headers=h)).status_code == 200
    # An HTML page (or script) renamed to .png is refused.
    html = base64.b64encode(b"<html><script>alert(1)</script></html>").decode()
    r = await client.post("/api/upload", json={"base64": html, "mimeType": "image/png"}, headers=h)
    assert r.status_code == 400 and "contents" in r.json()["error"]
    # Types outside the allow-list, broken base64 and oversized files.
    assert (await client.post("/api/upload", json={"base64": html, "mimeType": "text/html"}, headers=h)).status_code == 400
    assert (await client.post("/api/upload", json={"base64": "@@@", "mimeType": "image/png"}, headers=h)).status_code == 400
    big = base64.b64encode(b"%PDF-" + b"0" * (10 * 1024 * 1024)).decode()
    assert (await client.post("/api/upload", json={"base64": big, "mimeType": "application/pdf"}, headers=h)).status_code == 400
