"""Rain (rain.xyz): Visa principal member issuing USD Visa cards backed by pooled
USDC collateral. Every BukkaPay card is a Rain USD card spending from the
customer's IB (USD) wallet; the debit toggle can point it at the LB wallet
(converted at our rate, locked at authorisation - app.cards.processing).

Modes (RAIN_ENV):
* sandbox     simulated cards and signed events in BukkaPay's own format, so the
              whole card flow (create, freeze, reveal, real-time authorisation,
              settlement, reversal) runs end to end; refused in production.
* production  Rain's partner API. Rain's API reference is access-controlled
              (docs.rain.xyz); the live calls are wired once BukkaPay has the docs
              and an API key, and until then they refuse cleanly
              (IssuerUnavailable) instead of guessing at a money-moving API.

Real-time authorisation, settlement and reversal arrive at
/webhooks/rain/authorize, /webhooks/rain/settlement and /webhooks/rain/reversal
(aliases of the issuer-neutral card webhooks with X-Card-Issuer: rain).
"""

from __future__ import annotations

import hashlib
import hmac

from app.cards.issuers import (
    CardIssuer,
    CreatedCard,
    IssuerUnavailable,
    ProvisioningData,
    RevealSession,
    SandboxIssuer,
)
from app.core.config import get_settings

LIVE_PENDING = ("Rain's live card API is connected once BukkaPay has Rain's partner API docs and key "
                "(RAIN_API_KEY); cards are simulated until then")


class RainIssuer(CardIssuer):
    code = "rain"
    network = "visa"
    currencies = frozenset({"USD"})  # Rain cards bill in USD, settled in USDC

    def __init__(self) -> None:
        self._sandbox = SandboxIssuer()

    def _mode(self) -> str:
        s = get_settings()
        if s.rain_env == "sandbox":
            if s.is_production:
                raise IssuerUnavailable("Rain is in sandbox mode, which can't issue cards in production")
            return "sandbox"
        if not s.rain_api_key:
            raise IssuerUnavailable("Rain API key is not set (RAIN_API_KEY)")
        raise IssuerUnavailable(LIVE_PENDING)

    async def create_card(self, *, holder_name: str, reference: str, currency: str, form: str) -> CreatedCard:
        self._mode()
        if currency != "USD":
            raise IssuerUnavailable("Rain cards are USD cards: issue them on the IB (USD) wallet")
        card = await self._sandbox.create_card(holder_name=holder_name, reference=reference, currency=currency,
                                               form=form)
        card.issuer_card_id = "rain_" + card.issuer_card_id.removeprefix("sbxcard_")
        return card

    async def set_status(self, issuer_card_id: str, status: str) -> None:
        self._mode()

    async def reveal(self, issuer_card_id: str) -> RevealSession:
        self._mode()
        return await self._sandbox.reveal(issuer_card_id)

    async def provision_token(self, issuer_card_id: str, *, wallet: str, device: dict) -> ProvisioningData:
        self._mode()
        return await self._sandbox.provision_token(issuer_card_id, wallet=wallet, device=device)

    async def delete_token(self, issuer_token_id: str) -> None:
        self._mode()

    def webhook_secret(self) -> str | None:
        s = get_settings()
        if s.rain_env == "sandbox" and not s.is_production:
            return s.rain_webhook_secret or s.card_issuer_webhook_secret or s.sandbox_webhook_secret
        return s.rain_webhook_secret

    def verify_webhook(self, body: bytes, headers) -> bool:
        """BukkaPay format in sandbox (X-Card-Issuer-Signature). In production Rain's own
        signature scheme applies once documented; until then only an HMAC-SHA256 of the body
        with RAIN_WEBHOOK_SECRET in X-Rain-Signature is accepted."""
        s = get_settings()
        if s.rain_env == "sandbox" and not s.is_production:
            return super().verify_webhook(body, headers)
        secret, given = s.rain_webhook_secret, headers.get("X-Rain-Signature")
        if not secret or not given:
            return False
        return hmac.compare_digest(hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), given.strip())
