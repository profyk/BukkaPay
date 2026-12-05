"""Card acquirers for wallet top-ups and payment links: a hosted card page per country.

    Country                                   Acquirers, in order of preference
    South Africa                              stitch_card, then dpo (DPO's PayGate is licensed there)
    Botswana, Namibia, Zambia, Malawi,        dpo
    Zimbabwe, Kenya, Uganda, Tanzania,
    Rwanda, Ghana, Nigeria, Côte d'Ivoire,
    Ethiopia, Mauritius

DPO Pay (Network International) is listed only where it holds a licence and operates; add a country here
and in its provider coverage once DPO confirms it. The first acquirer that is live in the customer's country
(provider active, coverage live, code built) is used, so South Africa runs on DPO until Stitch's card API is in.
The card is charged in the customer's local wallet currency where the acquirer takes it, otherwise in USD.

Card numbers never touch BukkaPay: the customer pays on the acquirer's page (with 3-D Secure), then we
ask the acquirer for the result server-to-server. A notification or browser return only *triggers* that
check; nothing it carries is trusted.

Modes (CARD_TOPUP_MODE):
  off      default; no card top-ups.
  sandbox  development and tests: a simulated acquirer whose result is set through /api/dev/card-topup
           (or by tests). Refused in production.
  live     the real acquirers. DPO Pay uses its v6 XML API (createToken / verifyToken / refundToken).
           Stitch card checkout is a typed stub until Stitch's card API docs and credentials are in
           (TODO(vendor-docs)): it refuses, so South African card top-ups stay off rather than half-work.
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from decimal import Decimal
from xml.sax.saxutils import escape

import httpx

from app.core.config import get_settings

# Country → acquirer. Whether a country is actually usable is decided by its provider coverage
# (Admin → Network → Providers: status `live`, capability `collect_card`) on top of this table.
COUNTRY_ACQUIRERS: dict[str, list[str]] = {
    "ZA": ["stitch_card", "dpo"],
    **{cc: ["dpo"] for cc in ("BW", "NA", "ZM", "MW", "ZW", "KE", "UG", "TZ", "RW", "GH", "NG", "CI", "ET", "MU")},
}
# First choice per country (kept for callers that need one name).
COUNTRY_ACQUIRER: dict[str, str] = {cc: codes[0] for cc, codes in COUNTRY_ACQUIRERS.items()}
ALL_ACQUIRERS: tuple[str, ...] = ("dpo", "stitch_card")
# Currencies each acquirer can charge (before falling back to USD).
ACQUIRER_CURRENCIES: dict[str, set[str]] = {
    "stitch_card": {"ZAR"},
    "dpo": {"ZAR", "BWP", "NAD", "ZMW", "MWK", "USD", "KES", "UGX", "TZS", "RWF", "GHS", "NGN", "XOF", "ETB",
            "MUR"},
}
# Built and usable once configured (stitch_card waits for Stitch's card API docs).
BUILT = {"dpo"}
NAMES = {"stitch_card": "Stitch", "dpo": "DPO Pay", "sandbox": "Test acquirer"}


class AcquirerUnavailable(RuntimeError):
    """Not configured / switched off / not built for live yet. Nothing was charged."""


class AcquirerError(RuntimeError):
    """The acquirer refused the request. Nothing was charged."""


@dataclass
class Checkout:
    checkout_id: str
    url: str


@dataclass
class CardResult:
    status: str                      # pending | paid | failed
    amount: Decimal | None = None
    currency: str | None = None
    holder_name: str | None = None
    last4: str | None = None
    brand: str | None = None
    fingerprint: str | None = None   # stable per card where the acquirer gives one; else brand+last4+holder
    reason: str | None = None


def mode() -> str:
    s = get_settings()
    m = (s.card_topup_mode or "off").lower()
    if m == "sandbox" and s.is_production:
        return "off"  # never let a simulated card credit real wallets
    return m if m in ("sandbox", "live") else "off"


def acquirer_for(country: str | None) -> str | None:
    return COUNTRY_ACQUIRER.get((country or "").upper())


def candidates(country: str | None) -> list[str]:
    """Acquirers for this country in order of preference; only built ones outside sandbox."""
    codes = COUNTRY_ACQUIRERS.get((country or "").upper(), [])
    return codes if mode() == "sandbox" else [c for c in codes if c in BUILT]


async def pick(db, country: str | None, currency: str) -> str | None:
    """The first acquirer live for `collect_card` in this country and currency (provider active, coverage live)."""
    from app.core.errors import ApiError
    from app.network import banking

    for code in candidates(country):
        if currency not in ACQUIRER_CURRENCIES.get(code, set()):
            continue
        try:
            await banking.require_live(db, provider=code, country=country, capability="collect_card",
                                       currency=currency)
            return code
        except ApiError:
            continue
    return None


def fingerprint_of(r: CardResult) -> str | None:
    if r.fingerprint:
        return r.fingerprint[:120]
    if r.last4:
        return f"{(r.brand or 'card').lower()}:{r.last4}:{(r.holder_name or '').strip().lower()}"[:120]
    return None


# ─── sandbox ────────────────────────────────────────────────────────────────


class SandboxAcquirer:
    """Simulated hosted checkout. The result for a reference is set with `set_result` (dev endpoint / tests)."""

    code = "sandbox"

    @staticmethod
    def _key(reference: str) -> str:
        return f"card_topup:sandbox:{reference}"

    async def create_checkout(self, *, reference: str, amount: Decimal, currency: str, description: str,
                              customer: dict, return_url: str, notify_url: str) -> Checkout:
        # No real card page: the app shows "Simulate paid / declined" (POST /api/dev/card-topup/{reference}).
        app = get_settings().app_url.rstrip("/")
        return Checkout(checkout_id=f"sbx_{reference}", url=f"{app}/topup?card={reference}&sandbox=1")

    async def fetch(self, checkout_id: str) -> CardResult:
        from app.core.redis import get_redis

        raw = await get_redis().get(self._key(checkout_id.removeprefix("sbx_")))
        if not raw:
            return CardResult(status="pending")
        d = json.loads(raw)
        return CardResult(status=d["status"], amount=Decimal(d["amount"]) if d.get("amount") else None,
                          currency=d.get("currency"), holder_name=d.get("holderName"), last4=d.get("last4"),
                          brand=d.get("brand", "visa"), fingerprint=d.get("fingerprint"), reason=d.get("reason"))

    async def refund(self, checkout_id: str, amount: Decimal, currency: str, reason: str) -> str:
        return f"sbx_refund_{checkout_id}"

    @classmethod
    async def set_result(cls, reference: str, **result) -> None:
        from app.core.redis import get_redis

        await get_redis().set(cls._key(reference), json.dumps({k: str(v) if isinstance(v, Decimal) else v
                                                               for k, v in result.items()}), ex=86400)


# ─── DPO Pay (Network International) ─────────────────────────────────────────


class DpoAcquirer:
    """DPO Pay v6 XML API: createToken → hosted page payv2.php?ID=<token> → verifyToken.

    Result codes (DPO v6 docs): 000 paid, 900 not paid yet, 901 declined, 904 cancelled; anything else
    is treated as not paid. Before going live, confirm field names against DPO's current API docs and
    test with DPO's sandbox company token."""

    code = "dpo"

    def __init__(self) -> None:
        s = get_settings()
        if not (s.dpo_company_token and s.dpo_service_type):
            raise AcquirerUnavailable("DPO Pay isn't connected yet (DPO_COMPANY_TOKEN / DPO_SERVICE_TYPE)")
        self.token, self.service, self.base = s.dpo_company_token, s.dpo_service_type, s.dpo_api_base.rstrip("/")

    async def _call(self, body: str) -> ET.Element:
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                r = await http.post(f"{self.base}/API/v6/", content=body.encode(),
                                    headers={"Content-Type": "application/xml"})
        except httpx.HTTPError as e:
            raise AcquirerUnavailable(f"DPO Pay couldn't be reached: {e}") from e
        if r.status_code >= 400:
            raise AcquirerError(f"DPO Pay {r.status_code}")
        try:
            return ET.fromstring(r.text)
        except ET.ParseError as e:
            raise AcquirerError("DPO Pay sent an unreadable answer") from e

    @staticmethod
    def _t(root: ET.Element, tag: str) -> str | None:
        el = root.find(tag)
        return el.text.strip() if el is not None and el.text else None

    async def create_checkout(self, *, reference: str, amount: Decimal, currency: str, description: str,
                              customer: dict, return_url: str, notify_url: str) -> Checkout:
        from datetime import UTC, datetime

        x = escape
        body = (
            "<?xml version=\"1.0\" encoding=\"utf-8\"?><API3G>"
            f"<CompanyToken>{x(self.token)}</CompanyToken><Request>createToken</Request>"
            f"<Transaction><PaymentAmount>{amount:.2f}</PaymentAmount><PaymentCurrency>{x(currency)}</PaymentCurrency>"
            f"<CompanyRef>{x(reference)}</CompanyRef><RedirectURL>{x(return_url)}</RedirectURL>"
            f"<BackURL>{x(notify_url)}</BackURL><CompanyRefUnique>1</CompanyRefUnique><PTL>30</PTL>"
            f"<customerEmail>{x(customer.get('email') or '')}</customerEmail>"
            f"<customerFirstName>{x(customer.get('first_name') or '')}</customerFirstName>"
            f"<customerLastName>{x(customer.get('last_name') or '')}</customerLastName>"
            f"<customerCountry>{x(customer.get('country') or '')}</customerCountry>"
            "</Transaction><Services><Service>"
            f"<ServiceType>{x(self.service)}</ServiceType><ServiceDescription>{x(description)}</ServiceDescription>"
            f"<ServiceDate>{datetime.now(UTC):%Y/%m/%d %H:%M}</ServiceDate>"
            "</Service></Services></API3G>")
        root = await self._call(body)
        if self._t(root, "Result") != "000" or not self._t(root, "TransToken"):
            raise AcquirerError(self._t(root, "ResultExplanation") or "DPO Pay refused the payment")
        token = self._t(root, "TransToken")
        return Checkout(checkout_id=token, url=f"{self.base}/payv2.php?ID={token}")

    async def fetch(self, checkout_id: str) -> CardResult:
        body = ("<?xml version=\"1.0\" encoding=\"utf-8\"?><API3G>"
                f"<CompanyToken>{escape(self.token)}</CompanyToken><Request>verifyToken</Request>"
                f"<TransactionToken>{escape(checkout_id)}</TransactionToken></API3G>")
        root = await self._call(body)
        code = self._t(root, "Result")
        if code == "900":
            return CardResult(status="pending")
        if code != "000":
            return CardResult(status="failed", reason=self._t(root, "ResultExplanation") or code)
        amount = self._t(root, "TransactionAmount")
        return CardResult(
            status="paid", amount=Decimal(amount.replace(",", "")) if amount else None,
            currency=self._t(root, "TransactionCurrency"), holder_name=self._t(root, "CustomerName"),
            last4=(self._t(root, "CustomerCredit") or "")[-4:] or None,
            brand=(self._t(root, "CustomerCreditType") or "card").lower(),
            reason=self._t(root, "FraudExplnation"))

    async def refund(self, checkout_id: str, amount: Decimal, currency: str, reason: str) -> str:
        body = ("<?xml version=\"1.0\" encoding=\"utf-8\"?><API3G>"
                f"<CompanyToken>{escape(self.token)}</CompanyToken><Request>refundToken</Request>"
                f"<TransactionToken>{escape(checkout_id)}</TransactionToken><refundAmount>{amount:.2f}</refundAmount>"
                f"<refundDetails>{escape(reason[:200])}</refundDetails></API3G>")
        root = await self._call(body)
        if self._t(root, "Result") != "000":
            raise AcquirerError(self._t(root, "ResultExplanation") or "DPO Pay refused the refund")
        return f"dpo_refund_{checkout_id}"


# ─── Stitch (South Africa) ───────────────────────────────────────────────────


class StitchCardAcquirer:
    """Stitch card checkout. TODO(vendor-docs): Stitch's card payments API (hosted card page, 3-D Secure,
    result query, refunds, webhook signing) isn't public; fill these in from the docs Stitch sends with
    the card-acquiring contract. Until then this refuses, so South African card top-ups stay switched off."""

    code = "stitch_card"

    def __init__(self) -> None:
        raise AcquirerUnavailable("Card top-ups through Stitch switch on once Stitch's card API is connected")

    async def create_checkout(self, **_) -> Checkout:  # pragma: no cover - unreachable until built
        raise AcquirerUnavailable("not built")

    async def fetch(self, checkout_id: str) -> CardResult:  # pragma: no cover
        raise AcquirerUnavailable("not built")

    async def refund(self, checkout_id: str, amount: Decimal, currency: str, reason: str) -> str:  # pragma: no cover
        raise AcquirerUnavailable("not built")


def client(code: str):
    """The acquirer client for `code` in the current mode. Raises AcquirerUnavailable when it can't be used."""
    m = mode()
    if m == "off":
        raise AcquirerUnavailable("Card top-ups are switched off")
    if m == "sandbox":
        return SandboxAcquirer()
    if code == "dpo":
        return DpoAcquirer()
    if code == "stitch_card":
        return StitchCardAcquirer()
    raise AcquirerUnavailable(f"No card acquirer called {code}")
