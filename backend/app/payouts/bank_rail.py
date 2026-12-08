"""The sponsor-bank payout rail ("bank"): bank-account payouts paid by BukkaPay's own bank.

Unlike API rails, nothing is sent from here. `create_payout` accepts the instruction (our payout reference becomes
the ISO 20022 EndToEndId) and the payout waits as `submitted` until treasury puts it in a pain.001 payment file
(app.banking.service.create_file) and uploads that file to the bank. The bank's pain.002 status report and camt.053
statement are imported back and become ordinary payout status events (paid / failed / returned), so settlement,
reversal and refunds are the payout engine's existing ones.

Used for a country only when it is listed in BANK_RAIL_COUNTRIES and the payout goes to a bank account.
"""
from __future__ import annotations

from datetime import date

from app.payouts.rails import (
    PayoutInstruction,
    PayoutRail,
    PayoutResult,
    RailQuote,
    RailRejected,
    StatementLine,
    StatusEvent,
)


class BankFileRail(PayoutRail):
    code = "bank"

    async def quote(self, *, send, receive_currency, country, method) -> RailQuote:
        from app.core.money import Minor

        if method != "bank":
            raise RailRejected("The bank rail pays bank accounts only")
        return RailQuote(rail_fee=Minor(0, receive_currency))  # the bank's own charge is BukkaPay's cost

    async def create_payout(self, instruction: PayoutInstruction) -> PayoutResult:
        b = instruction.beneficiary
        if b.method != "bank" or not b.account_number:
            raise RailRejected("A bank account number is needed for a bank payout")
        if not (b.bank_code or b.branch_code):
            raise RailRejected("The recipient's bank code or branch code is needed for a bank payout")
        # Idempotent by construction: the reference is the payout's own, and a payout joins one file at most.
        return PayoutResult(provider_reference=instruction.reference, status="submitted")

    async def get_status(self, provider_reference: str) -> StatusEvent | None:
        return None  # statuses arrive in the bank's pain.002 / camt.053 files

    def verify_webhook(self, body: bytes, headers) -> bool:
        return False  # no webhooks: files are imported by treasury

    def parse_webhook(self, payload: dict) -> StatusEvent:
        raise RailRejected("The bank rail has no webhooks")

    async def statement(self, day: date) -> list[StatementLine]:
        return []  # camt.053 statements are reconciled on import (app.banking.service.import_camt053)
