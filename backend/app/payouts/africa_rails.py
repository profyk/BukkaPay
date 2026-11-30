"""Send-abroad payout rails, chosen by the recipient's country (app.payouts.rails.code_for_country):

* yellowcard - bank / mobile money in Yellow Card's payout countries (Botswana, Kenya,
  Nigeria, Ghana, Uganda, Tanzania, Malawi, Zambia and South Africa bank). One webhook
  URL for everything Yellow Card (/webhooks/yellowcard): SEND.* events without a
  wallet withdrawal behind them are send-abroad payouts (app.payments.yellowcard_service).
* zim_momo   - Zimbabwe USD mobile money (EcoCash USD, InnBucks) through a Paynow /
  Onafriq style aggregator; Yellow Card doesn't cover Zimbabwe. USD in, USD out: no FX.

Both run as deterministic mocks outside production until their keys are set; in
production without keys they refuse (RailUnavailable), never pretend to pay.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date

from app.core.config import get_settings
from app.core.money import Minor
from app.integrations import yellowcard as yc
from app.payouts.rails import (
    PayoutInstruction,
    PayoutRail,
    PayoutResult,
    RailQuote,
    RailRejected,
    RailUnavailable,
    StatementLine,
    StatusEvent,
)

# Where Yellow Card pays out (from its coverage tables; bank and/or mobile money).
YELLOWCARD_PAYOUT_COUNTRIES = {"ZA", "BW", "KE", "NG", "GH", "UG", "TZ", "MW", "ZM"}


class YellowCardPayoutRail(PayoutRail):
    code = "yellowcard"

    def _client(self) -> yc.Client:
        try:
            return yc.Client()
        except yc.YellowCardUnavailable as e:
            raise RailUnavailable(str(e)) from e

    async def quote(self, *, send, receive_currency, country, method) -> RailQuote:
        self._client()
        # Yellow Card's cost is inside its rate (it debits our USD balance); no separate fee.
        return RailQuote(rail_fee=Minor(0, send.currency))

    async def _network_id(self, client: yc.Client, country: str, channel: str, wanted: str | None) -> str | None:
        if not wanted:
            return None
        key = wanted.strip().lower()
        for n in await client.networks(country):
            if n.get("channelType", channel) != channel:
                continue
            if key in {str(n.get("id", "")).lower(), str(n.get("code", "")).lower(), str(n.get("name", "")).lower()}:
                return n["id"]
            if key in str(n.get("name", "")).lower():
                return n["id"]
        return None

    async def create_payout(self, instruction: PayoutInstruction) -> PayoutResult:
        b = instruction.beneficiary
        if b.country.upper() not in YELLOWCARD_PAYOUT_COUNTRIES:
            raise RailRejected(f"Yellow Card doesn't pay out in {b.country}")
        client = self._client()
        channel = "momo" if b.method == "mobile_wallet" else "bank"
        network = await self._network_id(client, b.country, channel, b.operator if channel == "momo" else b.bank_code)
        if network is None:
            raise RailRejected("The recipient's bank or mobile network isn't supported by Yellow Card")
        destination = {"accountType": channel, "accountNumber": b.msisdn if channel == "momo" else b.account_number,
                       "accountName": f"{b.first_name} {b.last_name}".strip(), "networkId": network}
        try:
            result = await client.submit_payment(
                sequence_id=instruction.idempotency_key, country=b.country, currency=instruction.receive.currency,
                local_amount=instruction.receive.to_decimal(), channel_type=channel, channel_id=None,
                destination=destination,
                sender={"name": instruction.sender.full_name, "country": instruction.sender.country,
                        "phone": instruction.sender.msisdn or ""},
                reason={"family": "gift", "school": "school-fees", "medical": "health"}.get(
                    (instruction.purpose or "").split("_")[0], "other"))
        except yc.YellowCardUnavailable as e:
            raise RailUnavailable(str(e)) from e
        except yc.YellowCardError as e:
            raise RailRejected(str(e)) from e
        return PayoutResult(provider_reference=str(result["id"]), status="submitted")

    async def get_status(self, provider_reference: str) -> StatusEvent | None:
        client = self._client()
        if client.mode == "mock":
            return None
        data = await client.get_payment(provider_reference)
        status = {"complete": "paid", "failed": "failed"}.get(yc.status_of(data.get("status")))
        if status is None:
            return None
        return StatusEvent(event_id=f"{provider_reference}:poll:{status}", provider_reference=provider_reference,
                           status=status, reason=data.get("errorCode"))

    def verify_webhook(self, body: bytes, headers) -> bool:
        return yc.verify_webhook(body, headers)

    def parse_webhook(self, payload: dict) -> StatusEvent:
        status = {"complete": "paid", "failed": "failed"}.get(yc.status_of(payload.get("status") or payload.get("event")),
                                                              "processing")
        return StatusEvent(event_id=f"{payload['id']}:{payload.get('event')}", provider_reference=str(payload["id"]),
                           status=status, reason=payload.get("errorCode"))

    async def statement(self, day: date) -> list[StatementLine]:
        # Yellow Card has no statement endpoint; payouts are reconciled per transfer (get_status).
        return []


class ZimMomoRail(PayoutRail):
    """Zimbabwe USD mobile money (EcoCash USD, InnBucks). The aggregator contract decides the
    exact API; this adapter fixes BukkaPay's side of it and runs as a mock until then."""

    code = "zim_momo"
    OPERATORS = {"ecocash", "innbucks", "onemoney", "telecash"}
    MOCK_SECRET = "mock-zim-momo-secret"

    def _mode(self) -> str:
        s = get_settings()
        if s.zim_momo_env == "mock":
            if s.is_production:
                raise RailUnavailable("Zimbabwe mobile money isn't connected yet (ZIM_MOMO_ENV=mock in production)")
            return "mock"
        if not (s.zim_momo_base_url and s.zim_momo_integration_id and s.zim_momo_integration_key):
            raise RailUnavailable("Zimbabwe mobile money keys are not set (ZIM_MOMO_*)")
        return s.zim_momo_env

    async def quote(self, *, send, receive_currency, country, method) -> RailQuote:
        self._mode()
        return RailQuote(rail_fee=Minor(0, send.currency))

    async def create_payout(self, instruction: PayoutInstruction) -> PayoutResult:
        b = instruction.beneficiary
        if b.country.upper() != "ZW" or instruction.receive.currency != "USD":
            raise RailRejected("Zimbabwe mobile money pays USD in Zimbabwe only")
        if b.method != "mobile_wallet" or (b.operator or "").lower() not in self.OPERATORS:
            raise RailRejected("Choose EcoCash, InnBucks, OneMoney or Telecash")
        if self._mode() == "mock":
            return PayoutResult(provider_reference="ZWM-" + secrets.token_hex(6).upper(), status="submitted")
        raise RailUnavailable("The Zimbabwe aggregator API is enabled once its contract and docs are in place")

    async def get_status(self, provider_reference: str) -> StatusEvent | None:
        self._mode()
        return None

    def _secret(self) -> str | None:
        s = get_settings()
        return self.MOCK_SECRET if s.zim_momo_env == "mock" and not s.is_production else s.zim_momo_webhook_secret

    def verify_webhook(self, body: bytes, headers) -> bool:
        secret, given = self._secret(), headers.get("X-ZimMomo-Signature")
        if not secret or not given:
            return False
        return hmac.compare_digest(hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(), given)

    def parse_webhook(self, payload: dict) -> StatusEvent:
        status = {"paid": "paid", "success": "paid", "failed": "failed", "cancelled": "failed"}.get(
            str(payload.get("status", "")).lower(), "processing")
        return StatusEvent(event_id=str(payload["id"]), provider_reference=str(payload["reference"]), status=status,
                           reason=payload.get("reason"))

    async def statement(self, day: date) -> list[StatementLine]:
        return []
