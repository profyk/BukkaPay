"""Yellow Card Payments API client (https://docs.yellowcard.engineering).

Authentication (every request):
    X-YC-Timestamp: <ISO-8601 UTC, within 5 minutes of Yellow Card's clock>
    Authorization:  YcHmacV1 <api key>:<signature>
    signature = base64(HMAC-SHA256(api secret,
                timestamp + path (with /business, no host or query) + METHOD
                + base64(sha256(raw body)) for POST/PUT))

Endpoints used (amounts: `amount` is USD, `localAmount` is local currency):
    GET  /business/channels?country=     deposit/withdraw channels (bank, momo)
    GET  /business/networks?country=     banks and mobile networks
    GET  /business/rates?currency=       local units per 1 USD (buy / sell)
    POST /business/receive               collection (pay-in), forceAccept
    GET  /business/receive/{id}
    POST /business/send                  payment (pay-out), forceAccept
    GET  /business/send/{id}
Webhooks: X-YC-Signature over the raw body; payload {id, sequenceId, status,
event: RECEIVE.* | SEND.*, errorCode?}.

Mode `mock` (no keys, never in production) answers like the API from
deterministic data so the whole app can be exercised end to end; the
simulate helpers produce correctly signed webhooks.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import httpx

from app.core.config import get_settings

BASE_URLS = {"sandbox": "https://sandbox.api.yellowcard.io", "production": "https://api.yellowcard.io"}
PREFIX = "/business"
MOCK_SECRET = "mock-yellowcard-secret"
# Indicative local-per-USD rates for mock mode only (buy = they sell us USD for local).
MOCK_RATES = {"ZAR": Decimal("18.20"), "BWP": Decimal("13.60"), "KES": Decimal("129.0"), "NGN": Decimal("1550"),
              "GHS": Decimal("15.40"), "ZMW": Decimal("26.5"), "UGX": Decimal("3700"), "TZS": Decimal("2650"),
              "MWK": Decimal("1735"), "USD": Decimal("1")}
COMPLETE = {"complete", "completed", "success"}
FAILED = {"failed", "expired", "cancelled", "canceled", "denied", "rejected", "refunded"}


class YellowCardError(Exception):
    pass


class YellowCardUnavailable(YellowCardError):
    """Not configured / switched off / mock in production / couldn't be reached. Nothing was sent."""


class YellowCardUncertain(YellowCardUnavailable):
    """The request went out but no answer came back (timeout, dropped connection): Yellow Card may or may
    not have acted on it. Never reverse money on this: keep it pending until a signed webhook (matched by our
    sequenceId) or reconciliation settles it."""


@dataclass
class Rate:
    currency: str
    buy: Decimal   # local units we pay per 1 USD when we buy USD (collections)
    sell: Decimal  # local units we get per 1 USD when we sell USD (payouts)


def mode() -> str:
    s = get_settings()
    if s.yellowcard_env == "mock":
        if s.is_production:
            raise YellowCardUnavailable("Yellow Card is not connected yet (YELLOWCARD_ENV=mock in production)")
        return "mock"
    if not (s.yellowcard_api_key and s.yellowcard_api_secret):
        raise YellowCardUnavailable("Yellow Card API keys are not set (YELLOWCARD_API_KEY / YELLOWCARD_API_SECRET)")
    return s.yellowcard_env


def is_available() -> bool:
    try:
        mode()
        return True
    except YellowCardUnavailable:
        return False


def sign_request(secret: str, timestamp: str, path: str, method: str, body: bytes | None) -> str:
    message = timestamp + path + method.upper()
    if method.upper() in ("POST", "PUT") and body is not None:
        message += base64.b64encode(hashlib.sha256(body).digest()).decode()
    return base64.b64encode(hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()).decode()


def _webhook_secret() -> str | None:
    s = get_settings()
    return MOCK_SECRET if s.yellowcard_env == "mock" and not s.is_production else (
        s.yellowcard_webhook_secret or s.yellowcard_api_secret)


def sign_webhook(body: bytes, secret: str | None = None) -> str:
    secret = secret or _webhook_secret() or ""
    if get_settings().yellowcard_webhook_signature == "sha256":
        return base64.b64encode(hashlib.sha256(body).digest()).decode()
    return base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()


def verify_webhook(body: bytes, headers) -> bool:
    given = headers.get("X-YC-Signature") or headers.get("x-yc-signature")
    secret = _webhook_secret()
    if not given or not secret:
        return False
    return hmac.compare_digest(sign_webhook(body, secret), given.strip())


def status_of(raw: str | None) -> str:
    """pending | complete | failed from Yellow Card's status/event vocabulary."""
    value = (raw or "").lower().split(".")[-1]
    if value in COMPLETE:
        return "complete"
    if value in FAILED:
        return "failed"
    return "pending"


class Client:
    def __init__(self) -> None:
        self.mode = mode()

    async def _call(self, method: str, path: str, *, params: dict | None = None, payload: dict | None = None) -> dict:
        s = get_settings()
        full = PREFIX + path
        body = json.dumps(payload, separators=(",", ":")).encode() if payload is not None else None
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        headers = {
            "X-YC-Timestamp": ts,
            "Authorization": f"YcHmacV1 {s.yellowcard_api_key}:"
                             f"{sign_request(s.yellowcard_api_secret or '', ts, full, method, body)}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(base_url=BASE_URLS[self.mode], timeout=20) as http:
                r = await http.request(method, full, params=params, content=body, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            # The connection never opened: the request was not delivered.
            raise YellowCardUnavailable("Yellow Card couldn't be reached. Please try again shortly.") from e
        except httpx.HTTPError as e:
            # Sent (or partly sent) without an answer: the outcome is unknown.
            raise YellowCardUncertain(f"No answer from Yellow Card ({type(e).__name__})") from e
        try:
            data = r.json()
        except ValueError:
            data = {"message": r.text[:300]}
        if r.status_code >= 400:
            raise YellowCardError(str(data.get("message") or data.get("error") or data)[:300])
        return data

    # ── reference data ───────────────────────────────────────────────────────
    async def channels(self, country: str) -> list[dict]:
        if self.mode == "mock":
            from app.wallets import provisioning

            ccy = provisioning.local_currency_for(country) or "USD"
            out = [{"id": f"mock-{country.lower()}-bank-in", "rampType": "deposit", "channelType": "bank",
                    "country": country.upper(), "currency": ccy, "status": "active", "min": 10, "max": 0},
                   {"id": f"mock-{country.lower()}-bank-out", "rampType": "withdraw", "channelType": "bank",
                    "country": country.upper(), "currency": ccy, "status": "active", "min": 50, "max": 0}]
            if country.upper() == "BW":
                out += [{"id": "mock-bw-momo-in", "rampType": "deposit", "channelType": "momo", "country": "BW",
                         "currency": "BWP", "status": "active", "min": 10, "max": 0},
                        {"id": "mock-bw-momo-out", "rampType": "withdraw", "channelType": "momo", "country": "BW",
                         "currency": "BWP", "status": "active", "min": 50, "max": 0}]
            return out
        return (await self._call("GET", "/channels", params={"country": country.upper()})).get("channels", [])

    async def networks(self, country: str) -> list[dict]:
        if self.mode == "mock":
            banks = {"ZA": ["Absa", "Capitec", "FNB", "Nedbank", "Standard Bank", "TymeBank"],
                     "BW": ["Absa Botswana", "FNB Botswana", "Stanbic Botswana"]}.get(country.upper(), ["Bank"])
            nets = [{"id": f"mock-{country.lower()}-{b.lower().replace(' ', '-')}", "name": b, "code": b[:4].upper(),
                     "country": country.upper(), "channelType": "bank", "status": "active"} for b in banks]
            if country.upper() == "BW":
                nets += [{"id": "mock-bw-myzaka", "name": "MyZaka", "code": "MYZAKA", "country": "BW",
                          "channelType": "momo", "status": "active"},
                         {"id": "mock-bw-orange", "name": "Orange Money", "code": "ORANGE", "country": "BW",
                          "channelType": "momo", "status": "active"}]
            return nets
        return (await self._call("GET", "/networks", params={"country": country.upper()})).get("networks", [])

    async def rate(self, currency: str) -> Rate:
        ccy = currency.upper()
        if self.mode == "mock":
            mid = MOCK_RATES.get(ccy)
            if mid is None:
                raise YellowCardError(f"No rate for {ccy}")
            return Rate(ccy, buy=(mid * Decimal("1.004")).quantize(Decimal("0.0001")),
                        sell=(mid * Decimal("0.996")).quantize(Decimal("0.0001")))
        rates = (await self._call("GET", "/rates", params={"currency": ccy})).get("rates", [])
        row = next((r for r in rates if (r.get("code") or r.get("currency")) == ccy), rates[0] if rates else None)
        if row is None:
            raise YellowCardError(f"No rate for {ccy}")
        return Rate(ccy, buy=Decimal(str(row["buy"])), sell=Decimal(str(row["sell"])))

    # ── collections (pay-in) ─────────────────────────────────────────────────
    async def submit_collection(self, *, sequence_id: str, country: str, currency: str, local_amount: Decimal,
                                channel_type: str, channel_id: str | None, customer_uid: str,
                                source: dict, redirect_url: str | None) -> dict:
        payload = {"sequenceId": sequence_id, "channelType": channel_type, "country": country.upper(),
                   "currency": currency.upper(), "localAmount": float(local_amount), "customerType": "retail",
                   "customerUID": customer_uid, "forceAccept": True, "source": source,
                   "recipient": {"name": "BukkaPay", "country": "ZA"}}
        if channel_id:
            payload["channelId"] = channel_id
        if redirect_url:
            payload["redirectUrl"] = redirect_url
        if self.mode == "mock":
            rate = await self.rate(currency)
            return {"id": "yc-rcv-" + secrets.token_hex(8), "sequenceId": sequence_id, "status": "pending",
                    "localAmount": float(local_amount), "currency": currency.upper(),
                    "amount": float((local_amount / rate.buy).quantize(Decimal("0.01"))),
                    "redirectUrl": f"{redirect_url or ''}" if channel_type == "bank" and country.upper() == "ZA" else None,
                    "bankInfo": {"name": "Yellow Card (mock)", "accountNumber": "0000000000",
                                 "reference": sequence_id}}
        return await self._call("POST", "/receive", payload=payload)

    async def get_collection(self, collection_id: str) -> dict:
        if self.mode == "mock":
            raise YellowCardError("Mock collections are completed by a simulated webhook")
        return await self._call("GET", f"/receive/{collection_id}")

    # ── payments (pay-out) ───────────────────────────────────────────────────
    async def submit_payment(self, *, sequence_id: str, country: str, currency: str, local_amount: Decimal,
                             channel_type: str, channel_id: str | None, destination: dict, sender: dict,
                             reason: str = "other") -> dict:
        payload = {"sequenceId": sequence_id, "channelType": channel_type, "country": country.upper(),
                   "currency": currency.upper(), "localAmount": float(local_amount), "reason": reason,
                   "customerType": "retail", "forceAccept": True, "destination": destination, "sender": sender}
        if channel_id:
            payload["channelId"] = channel_id
        if self.mode == "mock":
            rate = await self.rate(currency)
            return {"id": "yc-snd-" + secrets.token_hex(8), "sequenceId": sequence_id, "status": "pending",
                    "localAmount": float(local_amount), "currency": currency.upper(),
                    "amount": float((local_amount / rate.sell).quantize(Decimal("0.01")))}
        return await self._call("POST", "/send", payload=payload)

    async def get_payment(self, payment_id: str) -> dict:
        if self.mode == "mock":
            raise YellowCardError("Mock payments are completed by a simulated webhook")
        return await self._call("GET", f"/send/{payment_id}")


def webhook_payload(*, provider_id: str, sequence_id: str, kind: str, status: str,
                    amount_usd: Decimal | None = None, local_amount: Decimal | None = None,
                    error_code: str | None = None) -> dict:
    """A webhook body in Yellow Card's shape (used by mock mode and tests)."""
    event = f"{kind.upper()}.{status.upper()}"
    body = {"id": provider_id, "sequenceId": sequence_id, "status": status.lower(), "event": event,
            "executedAt": int(datetime.now(UTC).timestamp() * 1000), "sessionId": secrets.token_hex(6)}
    if amount_usd is not None:
        body["amount"] = float(amount_usd)
    if local_amount is not None:
        body["localAmount"] = float(local_amount)
    if error_code:
        body["errorCode"] = error_code
    return body
