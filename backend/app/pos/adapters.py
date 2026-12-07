"""POS integration adapters: each retailer / POS vendor environment translates its own request format into BukkaPay's
canonical checkout request, and BukkaPay's events into what that POS expects. The core (app.pos.service) only ever
sees CheckoutRequest, so a new retailer is a new adapter plus approved configuration — not a change to payments.

Implemented: "rest" — BukkaPay's own JSON API (/api/v1/pos/…), used by any POS that integrates directly.
Retailer- or vendor-specific adapters (POS middleware, ISO 8583 hosts…) are added only from that partner's
documented specification and certification requirements; none are claimed here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.core.errors import ApiError


@dataclass(frozen=True)
class CheckoutRequest:
    store_code: str
    terminal_code: str
    merchant_reference: str
    amount: Decimal
    currency: str
    description: str | None
    basket_reference: str | None
    pos_timestamp: datetime | None


class PosAdapter:
    code = "base"

    def parse_checkout(self, body: dict) -> CheckoutRequest:  # pragma: no cover - interface
        raise NotImplementedError

    def event_payload(self, event: str, data: dict) -> dict:
        return data


class RestAdapter(PosAdapter):
    """BukkaPay's JSON API. Field names: storeId, terminalId, merchantReference, amount ("123.45"), currency (ISO),
    description, basketReference, timestamp (ISO 8601)."""
    code = "rest"

    def parse_checkout(self, body: dict) -> CheckoutRequest:
        def text(key: str, *, required: bool = True, limit: int = 80) -> str | None:
            v = body.get(key)
            if v is None or str(v).strip() == "":
                if required:
                    raise ApiError(f"{key} is required", status_code=422)
                return None
            v = str(v).strip()
            if len(v) > limit:
                raise ApiError(f"{key} is too long (max {limit})", status_code=422)
            return v

        raw = body.get("amount")
        if isinstance(raw, float):
            raise ApiError("amount must be a string with up to 2 decimals, e.g. \"149.99\"", status_code=422)
        try:
            amount = Decimal(str(raw))
        except (InvalidOperation, TypeError):
            raise ApiError("amount must be a decimal string, e.g. \"149.99\"", status_code=422) from None
        if amount <= 0 or amount != amount.quantize(Decimal("0.01")) or amount > Decimal("10000000"):
            raise ApiError("amount must be positive with at most 2 decimals", status_code=422)
        currency = (text("currency", limit=3) or "").upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ApiError("currency must be an ISO 4217 code", status_code=422)
        ts = None
        if body.get("timestamp"):
            try:
                ts = datetime.fromisoformat(str(body["timestamp"]).replace("Z", "+00:00"))
            except ValueError:
                raise ApiError("timestamp must be ISO 8601", status_code=422) from None
        return CheckoutRequest(store_code=text("storeId") or "", terminal_code=text("terminalId") or "",
                               merchant_reference=text("merchantReference") or "", amount=amount, currency=currency,
                               description=text("description", required=False, limit=200),
                               basket_reference=text("basketReference", required=False), pos_timestamp=ts)


ADAPTERS: dict[str, PosAdapter] = {"rest": RestAdapter()}


def get(code: str) -> PosAdapter:
    adapter = ADAPTERS.get(code)
    if adapter is None:
        raise ApiError(f"POS adapter {code} isn't available", status_code=501)
    return adapter
