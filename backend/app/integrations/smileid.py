"""Smile ID (V3 API) — identity verification across Africa. Docs: https://docs.usesmileid.com

    POST /v3/token                 a short-lived token (15 min), minted server-side for each job; headers
                                   smileid-partner-id + smileid-api-key. Bound to the product, the user and the
                                   ID details, so the browser can't change what is being verified.
    Web SDK (hosted capture)       the customer's browser loads Smile's script with that token: consent,
                                   selfie with liveness and document photos go straight to Smile.
    GET  /v3/status/{job_id}       clear | attention | block | error | processing | not_found
    Webhook (callback_url)         the verdict; headers Response-Signature + Response-Timestamp, signature =
                                   base64(HMAC-SHA256(api_key, timestamp + partner_id + "sid_request")).

Sandbox keys only reach https://testapi.smileidentity.com and never verify real people; production refuses
sandbox mode (app.kyc.smile.mode()).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from dataclasses import dataclass

import httpx

from app.core.config import get_settings

SANDBOX = "https://testapi.smileidentity.com"
PRODUCTION = "https://api.smileidentity.com"
WEB_SDK_SCRIPT = "https://cdn.usesmileid.com/inline/v12/js/script.min.js"

# Smile's id_type per country and our document type (docs: ID coverage). South African ID numbers can also be
# checked against Home Affairs with a selfie (Biometric KYC); everything else is Document Verification.
DOC_ID_TYPES = {"national_id": "IDENTITY_CARD", "passport": "PASSPORT", "driver_license": "DRIVERS_LICENSE"}
BIOMETRIC_KYC = {("ZA", "national_id"): "NATIONAL_ID"}


class SmileIdError(Exception):
    pass


@dataclass
class Plan:
    product: str      # biometric_kyc | document_verification
    id_type: str


def plan_for(country: str | None, document_type: str) -> Plan:
    cc = (country or "").upper()
    if (cc, document_type) in BIOMETRIC_KYC:
        return Plan("biometric_kyc", BIOMETRIC_KYC[(cc, document_type)])
    return Plan("document_verification", DOC_ID_TYPES.get(document_type, "IDENTITY_CARD"))


def signature(api_key: str, partner_id: str, timestamp: str) -> str:
    msg = (timestamp + partner_id + "sid_request").encode()
    return base64.b64encode(hmac.new(api_key.encode(), msg, hashlib.sha256).digest()).decode()


def verify_webhook(signature_header: str | None, timestamp_header: str | None) -> bool:
    s = get_settings()
    if not (signature_header and timestamp_header and s.smile_id_partner_id and s.smile_id_api_key):
        return False
    keys = [k.strip() for k in s.smile_id_api_key.split(",") if k.strip()]  # rotation: several active keys
    return any(hmac.compare_digest(signature(k, s.smile_id_partner_id, timestamp_header), signature_header)
               for k in keys)


class Client:
    def __init__(self) -> None:
        s = get_settings()
        if not (s.smile_id_partner_id and s.smile_id_api_key):
            raise SmileIdError("Smile ID isn't configured (SMILE_ID_PARTNER_ID / SMILE_ID_API_KEY)")
        self.partner_id = s.smile_id_partner_id
        self.api_key = s.smile_id_api_key.split(",")[0].strip()
        self.sandbox = s.smile_id_sandbox
        self.base = SANDBOX if self.sandbox else PRODUCTION

    @property
    def environment(self) -> str:
        return "sandbox" if self.sandbox else "production"

    async def token(self, *, product: str, user_id: str, partner_params: dict[str, str], payload: dict) -> str:
        """A token for one verification. `payload` binds the ID details and the callback URL to it."""
        import json

        form = {"product": product, "user_id": user_id, "partner_params": json.dumps(partner_params),
                "payload": json.dumps(payload)}
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(f"{self.base}/v3/token", data=form,
                             headers={"smileid-partner-id": self.partner_id, "smileid-api-key": self.api_key})
        if r.status_code != 200 or not (r.json() or {}).get("token"):
            raise SmileIdError(f"Smile ID refused the verification session ({r.status_code})")
        return str(r.json()["token"])

    async def status(self, job_id: str) -> dict:
        token = await self.token(product="biometric_kyc", user_id="status", partner_params={}, payload={})
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{self.base}/v3/status/{job_id}",
                            headers={"SmileID-Token": token, "SmileID-Partner-ID": self.partner_id})
        if r.status_code == 404:
            return {"status": "not_found"}
        if r.status_code not in (200, 202):
            raise SmileIdError(f"Smile ID status check failed ({r.status_code})")
        return r.json()

    async def download(self, url: str) -> tuple[bytes, str]:
        """An image from a webhook's image_links (signed, valid ~15 minutes)."""
        if not url.startswith("https://"):
            raise SmileIdError("Image links must be https")
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as c:
            r = await c.get(url)
        if r.status_code != 200:
            raise SmileIdError(f"Couldn't fetch an image from Smile ID ({r.status_code})")
        return r.content, (r.headers.get("content-type") or "image/jpeg").split(";")[0].strip()
