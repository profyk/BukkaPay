"""The features BukkaPay knows about, with their safe starting state.

Seeded by migration 0059 and by the test bootstrap. A new feature ships
`coming_soon` or `disabled`; an admin turns it on in Admin → Features once the
integration works, the partner has approved the activity, the country and
currency are supported and compliance controls are in place.
"""

SEED: list[dict] = [
    {"key": "marketplace", "title": "Digital Marketplace", "category": "commerce", "status": "coming_soon",
     "account_types": ["personal"],
     "description": "Customers browse and buy digital products and subscriptions from approved merchants.",
     "dependency_note": "Turn on when sellers and products have been approved and fee rules are published."},
    {"key": "marketplace.checkout", "title": "Marketplace checkout", "category": "commerce", "status": "live",
     "account_types": ["personal"], "platforms": ["web"],
     "description": "Paying for marketplace products. Needs the Digital Marketplace feature too.",
     "dependency_note": "Off in the iOS/Android apps until Apple App Store and Google Play rules for digital "
                        "goods have been reviewed; web checkout only."},
    {"key": "marketplace.selling", "title": "Sell on the marketplace", "category": "commerce",
     "status": "coming_soon", "account_types": ["business"],
     "description": "Merchants list digital products and subscription plans.",
     "dependency_note": "Each seller still needs approval by an admin."},
    {"key": "subscriptions", "title": "My Subscriptions", "category": "commerce", "status": "coming_soon",
     "account_types": ["personal"],
     "description": "Customers subscribe to merchants' plans; renewals are paid from their wallet."},
    {"key": "subscriptions.card_payments", "title": "Pay subscriptions by card", "category": "cards",
     "status": "disabled", "account_types": ["personal"],
     "description": "Recurring card-not-present charges on the BukkaPay card.",
     "dependency_note": "Rain must confirm in writing that the BukkaPay card programme supports recurring "
                        "card-not-present payments for these merchant categories."},
    {"key": "global_payments", "title": "Global Payments", "category": "payments", "status": "live",
     "account_types": ["personal"], "min_kyc_level": 2,
     "description": "Cross-border payments on approved corridors only (Admin → Corridors)."},
    {"key": "merchant.global_payouts", "title": "Global payouts", "category": "payments",
     "status": "coming_soon", "account_types": ["business"],
     "description": "Merchants pay out their balance to approved beneficiaries in other currencies.",
     "dependency_note": "Needs live payout rails for the destination countries."},
    {"key": "developer_api", "title": "Developer API", "category": "developers", "status": "live",
     "account_types": ["business"],
     "description": "API keys, webhooks, checkout and subscription sessions."},
    {"key": "provider.zimbabwe_psp", "title": "Zimbabwe local on/off-ramp", "category": "providers",
     "status": "disabled", "countries": ["ZW"],
     "description": "Local USD / ZiG deposits and withdrawals through the Zimbabwe PSP.",
     "dependency_note": "Provider not selected yet: needs the contract, API documentation and sandbox "
                        "credentials (docs/ecosystem/zimbabwe-psp-onboarding.md)."},
]


# Every BukkaPay feature an admin can manage. `gates` are the API paths (regex on the path, /api/v1 already folded into
# /api) whose *new actions* (POST/PUT/PATCH/DELETE) the server refuses while the feature isn't live — reading history
# keeps working, and provider webhooks / admin routes are never gated (app.features.gate). Core features start live so
# listing them changes nothing until an admin flips a switch.
_ID = r"[^/]+"
CORE: list[dict] = [
    # Onboarding & accounts
    {"key": "onboarding.signup", "title": "New sign-ups", "category": "accounts", "status": "live",
     "description": "New personal and business accounts (email sign-up).", "gates": [r"^/api/auth/signup$"],
     "dependency_note": "Switching off stops new accounts only; existing customers keep signing in."},
    {"key": "kyc", "title": "Identity verification (KYC)", "category": "accounts", "status": "live",
     "description": "Customers submit ID documents and selfies.", "gates": [r"^/api/kyc/"]},
    {"key": "biometrics", "title": "Biometric sign-in & approval", "category": "accounts", "status": "live",
     "description": "Face ID / fingerprint enrolment on new devices.", "gates": [r"^/api/webauthn/register/"]},
    # Wallet & payments
    {"key": "wallet.send", "title": "Send money", "category": "payments", "status": "live",
     "description": "Wallet-to-wallet transfers between BukkaPay customers.", "gates": [r"^/api/transfer(/|$)"]},
    {"key": "wallet.request", "title": "Request money", "category": "payments", "status": "live",
     "description": "Ask someone to pay you; they pay from their wallet.", "gates": [r"^/api/payment-requests(/|$)"]},
    {"key": "wallet.qr_pay", "title": "Scan & pay (QR)", "category": "payments", "status": "live",
     "description": "Customers pay a shop's BukkaPay QR code.", "gates": [r"^/api/qr/pay$", rf"^/api/merchant-pay/{_ID}$"]},
    {"key": "wallet.claims", "title": "Send to anyone (claim links)", "category": "payments", "status": "live",
     "description": "Send money to someone without BukkaPay; they claim it to a wallet, bank or cash.",
     "gates": [r"^/api/claim-payments(/|$)", r"^/api/pickup/"]},
    {"key": "wallet.topup", "title": "Add money (top-ups)", "category": "payments", "status": "live",
     "description": "Top-ups by bank, card and mobile money.", "gates": [r"^/api/wallet/topup/"],
     "dependency_note": "Each rail also needs its provider live in the customer's country (Network → Providers)."},
    {"key": "wallet.withdraw", "title": "Withdraw to bank", "category": "payments", "status": "live",
     "description": "Customers cash out their wallet to a bank or mobile wallet.", "gates": [r"^/api/wallet/withdraw/"]},
    {"key": "wallet.move", "title": "Move between my wallets", "category": "payments", "status": "live",
     "description": "Move money between a customer's local and USD wallets.", "gates": [r"^/api/wallets/move"]},
    {"key": "fx.swap", "title": "Currency swap", "category": "payments", "status": "live",
     "description": "Swap between currencies at the published rate.", "gates": [r"^/api/swap$"]},
    {"key": "payouts.send_abroad", "title": "Send abroad (payouts)", "category": "payments", "status": "live",
     "description": "Customers pay bank accounts and mobile wallets in other countries.",
     "gates": [r"^/api/payouts/(quote|" + _ID + r"/confirm)$", r"^/api/transfers/cross-border$"]},
    {"key": "payment_links", "title": "Payment links", "category": "payments", "status": "live",
     "description": "Customers create links anyone can pay, and pay others' links.",
     "gates": [r"^/api/payment-links(/" + _ID + r"(/(pay-wallet|pay-stitch|pay-paynow|checkout))?)?$",
               r"^/api/payment-links/fx-quote$"]},
    {"key": "contributions", "title": "Contributions & stokvels", "category": "payments", "status": "live",
     "description": "Group savings, stokvels and contribution campaigns.",
     "gates": [r"^/api/contributions(/|$)", r"^/api/campaigns(/|$)"]},
    {"key": "autopays", "title": "Autopays (scheduled payments)", "category": "payments", "status": "live",
     "description": "Customers schedule repeat payments to people and businesses.", "gates": [r"^/api/autopays(/|$)"]},
    # Cards
    {"key": "cards.virtual", "title": "BukkaPay Visa card", "category": "cards", "status": "live",
     "description": "Issue, freeze, limits, replace and disputes on the virtual card.",
     "gates": [rf"^/api/wallets/{_ID}/issued-card$", r"^/api/issued-cards/"],
     "dependency_note": "Card payments themselves are approved by the issuer in real time; switching off stops "
                        "new cards and card changes, not card authorisations already in flight."},
    # Trade
    {"key": "trade.supplier_payments", "title": "Pay supplier invoices", "category": "trade", "status": "live",
     "description": "Customers and businesses pay supplier invoices (through trade compliance).",
     "gates": [r"^/api/trade/invoices/", r"^/api/trade-payments(/|$)"]},
    {"key": "trade.escrow", "title": "Trade escrow", "category": "trade", "status": "live",
     "description": "Buyer protection: money held until goods arrive.", "gates": [r"^/api/trade/escrows/"]},
    {"key": "merchant.trade_invoices", "title": "Send trade invoices", "category": "trade", "status": "live",
     "account_types": ["business"], "description": "Businesses issue AfCFTA trade invoices.",
     "gates": [rf"^/api/merchants/{_ID}/trade-invoices"]},
    # Merchants
    {"key": "merchant.collect", "title": "Get paid: QR & checkout links", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Businesses create QR codes and checkout links.",
     "gates": [rf"^/api/merchants/{_ID}/(qr|checkout-links)"]},
    {"key": "pos.customer", "title": "Pay at the till (POS Connect)", "category": "merchants", "status": "live",
     "description": "Customers scan a retailer's checkout QR and pay.", "gates": [r"^/api/pos/(scan|pay)$"]},
    {"key": "pos.merchant", "title": "POS Connect for retailers", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Retail POS systems create checkout payments and refunds.",
     "gates": [r"^/api/pos/(transactions|refunds)", rf"^/api/merchants/{_ID}/pos"]},
    {"key": "merchant.withdraw", "title": "Business payouts to bank", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Businesses withdraw their balance to their bank.",
     "gates": [rf"^/api/merchants/{_ID}/withdraw$"]},
    {"key": "merchant.bulk_payouts", "title": "Bulk payouts", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Businesses pay many people from one CSV.",
     "gates": [rf"^/api/merchants/{_ID}/payout-batches"]},
    {"key": "merchant.bills", "title": "Bills & billing links", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Businesses bill customers (school fees, levies, utilities).",
     "gates": [r"^/api/billing-links(/|$)"]},
    {"key": "merchant.plans", "title": "Merchant plans", "category": "merchants", "status": "live",
     "account_types": ["business"], "description": "Businesses choose or change their BukkaPay plan.",
     "gates": [rf"^/api/merchants/{_ID}/(subscribe|plan)"]},
    {"key": "agents.cash", "title": "Cash agents", "category": "merchants", "status": "live",
     "description": "Cash-in and cash-out at agent shops.",
     "gates": [r"^/api/agents/", rf"^/api/merchants/{_ID}/(agent|float)"]},
    # Lifestyle
    {"key": "travel", "title": "Flights & travel", "category": "lifestyle", "status": "live",
     "description": "Book and cancel flights paid from the wallet.", "gates": [r"^/api/travel/"]},
    {"key": "loyalty", "title": "Loyalty & challenges", "category": "lifestyle", "status": "live",
     "description": "Rewards points and savings challenges.", "gates": [r"^/api/challenges(/|$)"]},
    {"key": "support.chat", "title": "Live support chat", "category": "support", "status": "live",
     "description": "Customers chat with BukkaPay support.", "gates": [r"^/api/support-chat(/|$)"]},
]
SEED = SEED + CORE


def rows() -> list[dict]:
    out = []
    for f in SEED:
        out.append({"key": f["key"], "title": f["title"], "description": f.get("description"),
                    "category": f.get("category", "general"), "status": f["status"],
                    "min_kyc_level": f.get("min_kyc_level", 0), "account_types": f.get("account_types", []),
                    "countries": f.get("countries", []), "currencies": f.get("currencies", []),
                    "platforms": f.get("platforms", []), "message": f.get("message"),
                    "dependency_note": f.get("dependency_note")})
    return out
