"""Every BukkaPay feature in Admin → Features & providers: adds the core features (send money, top-ups, cards,
payment links, POS, trade, cash agents…) as feature flags so admins can pause or switch them off; the server gates new
actions on them (app.features.gate). Rows only: existing flags are never changed (ON CONFLICT DO NOTHING), and core
features start live so nothing changes until an admin flips a switch.

Revision ID: 0079_core_feature_flags
Revises: 0078_merchant_statement_sends
Create Date: 2026-12-09
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0079_core_feature_flags'
down_revision: Union[str, None] = '0078_merchant_statement_sends'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROWS = json.loads(r"""[
 {
  "key": "onboarding.signup",
  "title": "New sign-ups",
  "description": "New personal and business accounts (email sign-up).",
  "category": "accounts",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": "Switching off stops new accounts only; existing customers keep signing in."
 },
 {
  "key": "kyc",
  "title": "Identity verification (KYC)",
  "description": "Customers submit ID documents and selfies.",
  "category": "accounts",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "biometrics",
  "title": "Biometric sign-in & approval",
  "description": "Face ID / fingerprint enrolment on new devices.",
  "category": "accounts",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.send",
  "title": "Send money",
  "description": "Wallet-to-wallet transfers between BukkaPay customers.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.request",
  "title": "Request money",
  "description": "Ask someone to pay you; they pay from their wallet.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.qr_pay",
  "title": "Scan & pay (QR)",
  "description": "Customers pay a shop's BukkaPay QR code.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.claims",
  "title": "Send to anyone (claim links)",
  "description": "Send money to someone without BukkaPay; they claim it to a wallet, bank or cash.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.topup",
  "title": "Add money (top-ups)",
  "description": "Top-ups by bank, card and mobile money.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": "Each rail also needs its provider live in the customer's country (Network → Providers)."
 },
 {
  "key": "wallet.withdraw",
  "title": "Withdraw to bank",
  "description": "Customers cash out their wallet to a bank or mobile wallet.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "wallet.move",
  "title": "Move between my wallets",
  "description": "Move money between a customer's local and USD wallets.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "fx.swap",
  "title": "Currency swap",
  "description": "Swap between currencies at the published rate.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "payouts.send_abroad",
  "title": "Send abroad (payouts)",
  "description": "Customers pay bank accounts and mobile wallets in other countries.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "payment_links",
  "title": "Payment links",
  "description": "Customers create links anyone can pay, and pay others' links.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "contributions",
  "title": "Contributions & stokvels",
  "description": "Group savings, stokvels and contribution campaigns.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "autopays",
  "title": "Autopays (scheduled payments)",
  "description": "Customers schedule repeat payments to people and businesses.",
  "category": "payments",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "cards.virtual",
  "title": "BukkaPay Visa card",
  "description": "Issue, freeze, limits, replace and disputes on the virtual card.",
  "category": "cards",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": "Card payments themselves are approved by the issuer in real time; switching off stops new cards and card changes, not card authorisations already in flight."
 },
 {
  "key": "trade.supplier_payments",
  "title": "Pay supplier invoices",
  "description": "Customers and businesses pay supplier invoices (through trade compliance).",
  "category": "trade",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "trade.escrow",
  "title": "Trade escrow",
  "description": "Buyer protection: money held until goods arrive.",
  "category": "trade",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.trade_invoices",
  "title": "Send trade invoices",
  "description": "Businesses issue AfCFTA trade invoices.",
  "category": "trade",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.collect",
  "title": "Get paid: QR & checkout links",
  "description": "Businesses create QR codes and checkout links.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "pos.customer",
  "title": "Pay at the till (POS Connect)",
  "description": "Customers scan a retailer's checkout QR and pay.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "pos.merchant",
  "title": "POS Connect for retailers",
  "description": "Retail POS systems create checkout payments and refunds.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.withdraw",
  "title": "Business payouts to bank",
  "description": "Businesses withdraw their balance to their bank.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.bulk_payouts",
  "title": "Bulk payouts",
  "description": "Businesses pay many people from one CSV.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.bills",
  "title": "Bills & billing links",
  "description": "Businesses bill customers (school fees, levies, utilities).",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "merchant.plans",
  "title": "Merchant plans",
  "description": "Businesses choose or change their BukkaPay plan.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [
   "business"
  ],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "agents.cash",
  "title": "Cash agents",
  "description": "Cash-in and cash-out at agent shops.",
  "category": "merchants",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "travel",
  "title": "Flights & travel",
  "description": "Book and cancel flights paid from the wallet.",
  "category": "lifestyle",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "loyalty",
  "title": "Loyalty & challenges",
  "description": "Rewards points and savings challenges.",
  "category": "lifestyle",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 },
 {
  "key": "support.chat",
  "title": "Live support chat",
  "description": "Customers chat with BukkaPay support.",
  "category": "support",
  "status": "live",
  "min_kyc_level": 0,
  "account_types": [],
  "countries": [],
  "currencies": [],
  "platforms": [],
  "message": null,
  "dependency_note": null
 }
]""")

INSERT = sa.text(
    "INSERT INTO feature_flags (key, title, description, category, status, min_kyc_level, account_types, countries, "
    "currencies, platforms, message, dependency_note) VALUES (:key, :title, :description, :category, :status, "
    ":min_kyc_level, CAST(:account_types AS jsonb), CAST(:countries AS jsonb), CAST(:currencies AS jsonb), "
    "CAST(:platforms AS jsonb), :message, :dependency_note) ON CONFLICT (key) DO NOTHING")


def upgrade() -> None:
    conn = op.get_bind()
    for r in ROWS:
        conn.execute(INSERT, {**r, **{k: json.dumps(r[k]) for k in ("account_types", "countries", "currencies",
                                                                      "platforms")}})


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM feature_flags WHERE key = ANY(:keys)"),
                          {"keys": [r["key"] for r in ROWS]})
