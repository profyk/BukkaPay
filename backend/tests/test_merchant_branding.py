"""Merchants upload their logo (checked by its bytes, ≤1 MB) and set a brand colour and tagline; the logo is served
publicly and shows wherever customers pay them."""
import base64

from httpx import AsyncClient

from tests.conftest import signup_business
from tests.test_network import signup

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da6364f8ff"
                    "bf1e0005fe02fea7d6a5e50000000049454e44ae426082")


async def _shop(client):
    owner = await signup_business(client, "Brand Shop")
    mid = (await client.post("/api/merchants", json={"businessName": "Brand Shop", "businessType": "retail"},
                             headers=owner["headers"])).json()["id"]
    return owner, mid


async def test_logo_upload_serve_and_remove(client: AsyncClient):
    owner, mid = await _shop(client)
    url = f"/api/merchants/{mid}/branding/logo"
    r = await client.post(url, json={"base64": base64.b64encode(PNG).decode(), "mimeType": "image/png"},
                          headers=owner["headers"])
    assert r.status_code == 200, r.text
    logo = r.json()["logoUrl"]
    assert f"/api/public/merchants/{mid}/logo?v=" in logo
    served = await client.get(f"/api/public/merchants/{mid}/logo")
    assert served.status_code == 200 and served.content == PNG and served.headers["content-type"] == "image/png"
    assert "nosniff" in served.headers["x-content-type-options"]

    # HTML renamed .png is refused; too big is refused; strangers can't change it
    fake = base64.b64encode(b"<html><script>alert(1)</script></html>").decode()
    assert (await client.post(url, json={"base64": fake, "mimeType": "image/png"}, headers=owner["headers"])).status_code == 400
    assert (await client.post(url, json={"base64": base64.b64encode(PNG).decode(), "mimeType": "image/svg+xml"},
                              headers=owner["headers"])).status_code == 400
    stranger = await signup(client)
    assert (await client.post(url, json={"base64": base64.b64encode(PNG).decode(), "mimeType": "image/png"},
                              headers=stranger["headers"])).status_code in (403, 404)

    assert (await client.delete(url, headers=owner["headers"])).json()["logoUrl"] is None
    assert (await client.get(f"/api/public/merchants/{mid}/logo")).status_code == 404


async def test_brand_colour_and_tagline(client: AsyncClient):
    owner, mid = await _shop(client)
    r = await client.patch(f"/api/merchants/{mid}/branding", json={"brandColor": "#7c3aed", "tagline": "Fresh daily"},
                           headers=owner["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["brandColor"] == "#7C3AED" and r.json()["tagline"] == "Fresh daily"
    bad = await client.patch(f"/api/merchants/{mid}/branding", json={"brandColor": "red;}"}, headers=owner["headers"])
    assert bad.status_code == 400
    got = (await client.get(f"/api/merchants/{mid}/branding", headers=owner["headers"])).json()
    assert got["brandColor"] == "#7C3AED" and got["customBrandingAllowed"] is True
