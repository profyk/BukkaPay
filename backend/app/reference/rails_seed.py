"""Yellow Card rail, default pricing and FX pairs (migration 0050 and the test/local bootstrap).

Additive and idempotent: never overwrites what an admin has changed.

- payment_providers `yellowcard` (inactive until keys + contract) with coverage
  ZA (bank in/out, ZAR) and BW (bank + mobile money in/out, BWP), status
  `contracting`: the app lists it as "coming soon" until an admin marks it live.
- fee_schedules (Admin -> Fees, versioned by effective dates):
    move_lb_to_ib / move_ib_to_lb   2.0 % on top        (ZA, BW)
    fx_deposit_conversion           2.0 % of the USD    (auto-convert deposits)
    fx_withdrawal_conversion        2.0 %                (withdrawing from USD)
    withdrawal                      R10.00 ZA, P8.00 BW, $1.00 ZW, $0.60 from USD
    deposit                         nothing seeded = 0 (BukkaPay absorbs the rail cost)
- currency_corridors (with_pairs) USD/ZAR/BWP both ways plus USD/ZAR -> payout
  currencies, rate 0 until the live feed prices them (quotes refuse a 0 rate).
"""

from __future__ import annotations

from sqlalchemy import text

FEES = [
    # product, country, currency, percentage, fixed
    ("move_lb_to_ib", "ZA", "ZAR", "2.0", "0"), ("move_ib_to_lb", "ZA", "USD", "2.0", "0"),
    ("move_lb_to_ib", "BW", "BWP", "2.0", "0"), ("move_ib_to_lb", "BW", "USD", "2.0", "0"),
    ("fx_deposit_conversion", None, "USD", "2.0", "0"),
    ("fx_withdrawal_conversion", None, "USD", "2.0", "0"),
    ("withdrawal", "ZA", "ZAR", "0", "10.00"), ("withdrawal", "ZA", "USD", "0", "0.60"),
    ("withdrawal", "BW", "BWP", "0", "8.00"), ("withdrawal", "BW", "USD", "0", "0.60"),
    ("withdrawal", "ZW", "USD", "0", "1.00"),
    # Southern Africa: moving between the local and USD wallets, same 2% as South Africa / Botswana.
    ("move_lb_to_ib", "NA", "NAD", "2.0", "0"), ("move_ib_to_lb", "NA", "USD", "2.0", "0"),
    ("move_lb_to_ib", "ZM", "ZMW", "2.0", "0"), ("move_ib_to_lb", "ZM", "USD", "2.0", "0"),
    ("move_lb_to_ib", "MZ", "MZN", "2.0", "0"), ("move_ib_to_lb", "MZ", "USD", "2.0", "0"),
    ("move_lb_to_ib", "LS", "LSL", "2.0", "0"), ("move_ib_to_lb", "LS", "USD", "2.0", "0"),
    ("move_lb_to_ib", "SZ", "SZL", "2.0", "0"), ("move_ib_to_lb", "SZ", "USD", "2.0", "0"),
    ("move_lb_to_ib", "MW", "MWK", "2.0", "0"), ("move_ib_to_lb", "MW", "USD", "2.0", "0"),
    ("move_lb_to_ib", "AO", "AOA", "2.0", "0"), ("move_ib_to_lb", "AO", "USD", "2.0", "0"),
]
PAIRS = [("ZAR", "USD"), ("USD", "ZAR"), ("BWP", "USD"), ("USD", "BWP"), ("ZAR", "BWP"), ("BWP", "ZAR")]
# Southern Africa: every local currency both ways with USD, and the rand-linked currencies (NAD, LSL, SZL,
# pegged 1:1) with ZAR, so local wallets can swap, move to USD and receive from South Africa.
REGION = ["NAD", "ZMW", "MZN", "LSL", "SZL", "MWK", "AOA"]
PAIRS += [(c, "USD") for c in REGION] + [("USD", c) for c in ("LSL", "SZL", "AOA")]
PAIRS += [(c, "ZAR") for c in ("NAD", "LSL", "SZL")] + [("ZAR", c) for c in ("LSL", "SZL")]
PAIRS += [("BWP", c) for c in ("NAD", "ZMW")] + [(c, "BWP") for c in ("NAD", "ZMW")]
PAYOUT_CCYS = ["ZMW", "NAD", "MZN", "MWK", "KES", "UGX", "TZS", "GHS", "NGN"]
COVERAGE = [
    ("ZA", '["collect_bank", "payout_bank"]', '["ZAR"]'),
    ("BW", '["collect_bank", "collect_mobile_money", "payout_bank", "payout_mobile_money"]', '["BWP"]'),
]


def statements(*, with_pairs: bool = True) -> list[tuple]:
    out: list[tuple] = [(text(
        "INSERT INTO payment_providers (id, code, name, provider_type, country_code, currencies, methods, mode, "
        "status, webhook_status, limits, credentials_ref, created_at, updated_at) VALUES (gen_random_uuid(), "
        "'yellowcard', 'Yellow Card (local bank & mobile money)', 'psp', NULL, CAST(:ccys AS jsonb), "
        "CAST(:methods AS jsonb), 'sandbox', 'inactive', 'not_configured', CAST('{}' AS jsonb), "
        "'YELLOWCARD_API_KEY/YELLOWCARD_API_SECRET', now(), now()) ON CONFLICT (code) DO NOTHING"),
        {"ccys": '["ZAR", "BWP", "USD"]',
         "methods": '["collect_bank", "collect_mobile_money", "payout_bank", "payout_mobile_money"]'})]
    for cc, caps, ccys in COVERAGE:
        out.append((text(
            "INSERT INTO provider_countries (id, provider_id, country_code, capabilities, currencies, status, notes, "
            "created_at, updated_at) SELECT gen_random_uuid(), p.id, :cc, CAST(:caps AS jsonb), CAST(:ccys AS jsonb), "
            "'contracting', :notes, now(), now() FROM payment_providers p WHERE p.code = 'yellowcard' "
            "ON CONFLICT (provider_id, country_code) DO NOTHING"),
            {"cc": cc, "caps": caps, "ccys": ccys,
             "notes": "Yellow Card Payments API. Mark live once API keys are set and the contract is signed."}))
    for product, cc, ccy, pct, fixed in FEES:
        out.append((text(
            "INSERT INTO fee_schedules (id, product, country_code, currency, percentage, fixed, priority, active, "
            "created_at, updated_at) SELECT gen_random_uuid(), CAST(:product AS varchar), CAST(:cc AS varchar), "
            "CAST(:ccy AS varchar), CAST(:pct AS numeric), CAST(:fixed AS numeric), 0, true, now(), now() "
            "WHERE EXISTS (SELECT 1 FROM currencies WHERE code = CAST(:ccy AS varchar)) "
            "AND (CAST(:cc AS varchar) IS NULL OR EXISTS (SELECT 1 FROM countries WHERE code = CAST(:cc AS varchar))) "
            "AND NOT EXISTS (SELECT 1 FROM fee_schedules WHERE product = CAST(:product AS varchar) "
            "AND country_code IS NOT DISTINCT FROM CAST(:cc AS varchar) AND currency = CAST(:ccy AS varchar))"),
            {"product": product, "cc": cc, "ccy": ccy, "pct": pct, "fixed": fixed}))
    if with_pairs:
        for src, dst in PAIRS + [("USD", c) for c in PAYOUT_CCYS] + [("ZAR", c) for c in PAYOUT_CCYS]:
            out.append((text(
                "INSERT INTO currency_corridors (id, from_currency, to_currency, exchange_rate, fee_percentage, "
                "fee_fixed, min_amount, max_amount, is_active, created_at, updated_at) "
                "SELECT gen_random_uuid(), CAST(:src AS varchar), CAST(:dst AS varchar), 0, 1.75, 0, 10, 50000, true, "
                "now(), TIMESTAMPTZ '2000-01-01 00:00:00+00' "
                "WHERE EXISTS (SELECT 1 FROM currencies WHERE code = CAST(:src AS varchar)) "
                "AND EXISTS (SELECT 1 FROM currencies WHERE code = CAST(:dst AS varchar)) "
                "AND NOT EXISTS (SELECT 1 FROM currency_corridors WHERE from_currency = CAST(:src AS varchar) "
                "AND to_currency = CAST(:dst AS varchar))"),
                {"src": src, "dst": dst}))
    return out
