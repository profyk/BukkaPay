"""Paynow (Zimbabwe) — HTTP client written from Paynow's own developer documentation
(https://developers.paynow.co.zw/docs/paynow/…): initiate_transaction, express_checkout_transactions,
status_update, polling_status, generating_hash, validating_hash, test_mode.

Protocol (no SDK):
- Requests are application/x-www-form-urlencoded POSTs; responses are form-encoded strings, not JSON.
- Web checkout:     POST https://www.paynow.co.zw/interface/initiatetransaction → browserurl + pollurl
- Express checkout: POST https://www.paynow.co.zw/interface/remotetransaction (method + phone) → pollurl
  (InnBucks also returns authorizationcode; O'mari returns otpreference + remoteotpurl for the customer's OTP)
- Status: Paynow POSTs to our resulturl; we confirm by POSTing an empty body to the pollurl.
- Hash: SHA-512 (uppercase hex) of all values in message order (except `hash`) — raw values, NOT URL-encoded
  ("do not URL encode each value before joining it") — followed by the integration key. Inbound messages are
  URL-decoded first, then hashed the same way. Checked against the docs' vector in tests/test_paynow.py.
- Only status "Paid" means the money is ours to credit.

Modes (PAYNOW_MODE): off (default) | test | live. Paynow's test mode is a property of the integration on
Paynow's side (no real money); we refuse "test" in production so fake payments can never credit wallets.
In test mode `authemail` must be the merchant account's login email (PAYNOW_AUTH_EMAIL).
"""
from __future__ import annotations

import hashlib
import hmac
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx

from app.core.config import get_settings

INITIATE_URL = "https://www.paynow.co.zw/interface/initiatetransaction"
REMOTE_URL = "https://www.paynow.co.zw/interface/remotetransaction"
# Express checkout methods (docs: express_checkout_transactions). Card (vmc) / zimswitch express needs card
# tokens we don't hold, so cards go through the web checkout page instead.
MOBILE_METHODS = {"ecocash": "EcoCash", "onemoney": "OneMoney", "innbucks": "InnBucks", "omari": "O'mari"}
PAID = "paid"
FAILED = {"cancelled", "failed", "refunded", "disputed"}
HELD = {"awaiting delivery", "delivered"}  # paid but held in Paynow suspense: never auto-credited


class PaynowUnavailable(Exception):
    """Not configured / switched off here."""


class PaynowError(Exception):
    """Paynow refused or answered with something we can't trust."""


def _base() -> str:
    """Paynow's API, or (outside production only) a fake server for end-to-end tests: PAYNOW_API_BASE."""
    s = get_settings()
    if s.paynow_api_base and not s.is_production:
        return s.paynow_api_base.rstrip("/")
    return "https://www.paynow.co.zw"


def initiate_url() -> str:
    return _base() + "/interface/initiatetransaction"


def remote_url() -> str:
    return _base() + "/interface/remotetransaction"


def mode() -> str:
    s = get_settings()
    m = (s.paynow_mode or "off").lower()
    if m == "test" and s.is_production:
        return "off"  # never let a test integration credit real wallets
    return m if m in ("test", "live") else "off"


def _creds() -> tuple[str, str]:
    s = get_settings()
    if mode() == "off" or not (s.paynow_integration_id and s.paynow_integration_key):
        raise PaynowUnavailable("Paynow isn't connected yet")
    return s.paynow_integration_id.strip(), s.paynow_integration_key.strip()


def make_hash(values: list[str], key: str) -> str:
    return hashlib.sha512(("".join(values) + key).encode("utf-8")).hexdigest().upper()


def sign(fields: list[tuple[str, str]], key: str) -> list[tuple[str, str]]:
    return [*fields, ("hash", make_hash([v for _, v in fields], key))]


def parse(body: str) -> list[tuple[str, str]]:
    """Form string → [(lowercased key, decoded value)] in received order."""
    return [(k.lower(), v) for k, v in parse_qsl(body.strip(), keep_blank_values=True)]


def verify(pairs: list[tuple[str, str]], key: str) -> bool:
    given = next((v for k, v in pairs if k == "hash"), None)
    if not given:
        return False
    expected = make_hash([v for k, v in pairs if k != "hash"], key)
    return hmac.compare_digest(expected, given.strip().upper())


def _amount(amount: Decimal) -> str:
    return f"{Decimal(amount):.2f}"


def _is_paynow_url(url: str) -> bool:
    if _base() != "https://www.paynow.co.zw":  # E2E fake server (never in production)
        return url.startswith(_base() + "/")
    host = (urlparse(url).hostname or "").lower()
    return urlparse(url).scheme == "https" and (host == "paynow.co.zw" or host.endswith(".paynow.co.zw"))


async def _post(url: str, fields: list[tuple[str, str]] | None) -> str:
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(url, content=urlencode(fields) if fields else b"",
                            headers={"Content-Type": "application/x-www-form-urlencoded"})
    if r.status_code >= 500:
        raise PaynowError(f"Paynow is unavailable (HTTP {r.status_code})")
    return r.text


def _checked(body: str, key: str) -> dict[str, str]:
    pairs = parse(body)
    data = dict(pairs)
    if data.get("status", "").lower() == "error":
        raise PaynowError(data.get("error") or "Paynow refused the payment")
    if not verify(pairs, key):
        raise PaynowError("Paynow's reply failed the signature check")
    return data


def auth_email(payer_email: str | None) -> str:
    s = get_settings()
    if mode() == "test":
        return s.paynow_auth_email or payer_email or ""
    return payer_email or ""


async def initiate_web(*, reference: str, amount: Decimal, info: str, return_url: str, result_url: str,
                       email: str | None) -> dict[str, str]:
    """Paynow's hosted page (cards, Zimswitch and every method enabled on the integration)."""
    iid, key = _creds()
    fields = [("id", iid), ("reference", reference), ("amount", _amount(amount)), ("additionalinfo", info[:200]),
              ("returnurl", return_url), ("resulturl", result_url)]
    if auth_email(email):
        fields.append(("authemail", auth_email(email)))
    fields.append(("status", "Message"))
    data = _checked(await _post(initiate_url(), sign(fields, key)), key)
    if not (_is_paynow_url(data.get("browserurl", "")) and _is_paynow_url(data.get("pollurl", ""))):
        raise PaynowError("Paynow returned an unexpected payment address")
    return data


async def initiate_mobile(*, reference: str, amount: Decimal, info: str, return_url: str, result_url: str,
                          email: str, phone: str, method: str) -> dict[str, str]:
    """Express checkout: the customer approves on their phone (EcoCash/OneMoney USSD prompt, InnBucks code,
    O'mari OTP)."""
    iid, key = _creds()
    if method not in MOBILE_METHODS:
        raise PaynowError("Choose EcoCash, OneMoney, InnBucks or O'mari")
    email = auth_email(email)
    if not email:
        raise PaynowError("An email address is needed for mobile payments")
    fields = [("id", iid), ("reference", reference), ("amount", _amount(amount)), ("additionalinfo", info[:200]),
              ("returnurl", return_url), ("resulturl", result_url), ("authemail", email),
              ("phone", phone), ("method", method), ("status", "Message")]
    data = _checked(await _post(remote_url(), sign(fields, key)), key)
    if not _is_paynow_url(data.get("pollurl", "")):
        raise PaynowError("Paynow returned an unexpected status address")
    if data.get("remoteotpurl") and not _is_paynow_url(data["remoteotpurl"]):
        raise PaynowError("Paynow returned an unexpected OTP address")
    return data


async def submit_otp(remote_otp_url: str, otp: str) -> dict[str, str]:
    iid, key = _creds()
    if not _is_paynow_url(remote_otp_url):
        raise PaynowError("Unexpected OTP address")
    return _checked(await _post(remote_otp_url, sign([("id", iid), ("otp", otp), ("status", "Message")], key)), key)


async def poll(poll_url: str) -> dict[str, str]:
    """Empty POST to the pollurl → verified status message (reference, amount, paynowreference, status…)."""
    _, key = _creds()
    if not _is_paynow_url(poll_url):
        raise PaynowError("Unexpected status address")
    return _checked(await _post(poll_url, None), key)


def verify_update(body: str) -> dict[str, str] | None:
    """A status update POSTed to our resulturl: the decoded fields if the hash is right, else None."""
    try:
        _, key = _creds()
    except PaynowUnavailable:
        return None
    pairs = parse(body)
    return dict(pairs) if verify(pairs, key) else None
