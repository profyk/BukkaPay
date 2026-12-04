"""Indexes on foreign keys used for lookups (QA audit 2026-12-04: these had none).

Declared here, once, against the model columns, so create_all (tests) and migration 0067 build the same thing.
Journal-entry references (debit_entry_id, settle_entry_id…) are deliberately not indexed: entries are
append-only and looked up by their own id.
"""
from sqlalchemy import Index

from app.models.cards import CardAuthorization, CardDispute
from app.models.commerce import MarketplaceOrder
from app.models.ledger import FundingRequest, WithdrawalRequest
from app.models.payouts import Payout
from app.models.platform import Transfer

PERF_INDEXES = [
    Index("ix_transfers_sender_card_id", Transfer.sender_card_id),
    Index("ix_transfers_recipient_card_id", Transfer.recipient_card_id),
    Index("ix_card_authorizations_wallet_card_id", CardAuthorization.wallet_card_id),
    Index("ix_card_disputes_user_id", CardDispute.user_id),
    Index("ix_payouts_source_wallet_id", Payout.source_wallet_id),
    Index("ix_payouts_recipient_id", Payout.recipient_id),
    Index("ix_withdrawal_requests_wallet_card_id", WithdrawalRequest.wallet_card_id),
    Index("ix_funding_requests_wallet_card_id", FundingRequest.wallet_card_id),
    Index("ix_marketplace_orders_wallet_id", MarketplaceOrder.wallet_id),
    Index("ix_marketplace_orders_product_id", MarketplaceOrder.product_id),
]
