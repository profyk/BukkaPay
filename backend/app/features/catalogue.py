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
