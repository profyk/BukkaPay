"""Money health for a business: what its own numbers say, and plain advice on what to do about it.

Everything comes from the business's BukkaPay records (sales, refunds, fees, balance, customers) — no guesses about
money it holds elsewhere. Advice is general business-money practice (cash buffer, separating tax money, refunds,
customer concentration…), never investment advice. Some tools need a plan with `advanced_insights`: the API says
which are locked so the dashboard can show what upgrading unlocks.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import service as analytics
from app.models.ledger import LedgerAccount
from app.models.merchant import Merchant

ZERO = Decimal("0")
# South Africa: VAT registration is compulsory above R1 million of taxable sales in 12 months (SARS).
VAT_THRESHOLDS = {"ZA": Decimal("1000000")}


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _pct(part: Decimal, whole: Decimal) -> float | None:
    return float(round(part / whole * 100, 1)) if whole else None


async def report(db: AsyncSession, merchant: Merchant) -> dict:
    from app.plans import service as plans

    limits = await plans.limits_for(db, merchant)
    advanced = bool(limits.get("advanced_insights")) if limits else True  # no published plan → nothing is locked
    month = await analytics.merchant(db, merchant, days=30)
    quarter = await analytics.merchant(db, merchant, days=90)
    t, q = month["totals"], quarter["totals"]
    sales, refunds, count = _d(t["sales"]), _d(t["refunds"]), int(t["count"])
    q_sales = _d(q["sales"])
    ccy = month["currency"]
    balance = _d((await db.execute(select(LedgerAccount.balance).where(
        LedgerAccount.code == f"merchant:{merchant.id}:{ccy}"))).scalar_one_or_none())
    from app.merchants.statements import fee_months

    fees_month = sum((r["fees"] for r in await fee_months(db, merchant)
                      if r["currency"] == ccy and r["period"] == datetime.now(UTC).strftime("%Y-%m")), ZERO)
    top = month.get("topCustomers") or []
    top_share = _pct(_d(top[0]["amount"]), sales) if top and sales else None
    daily = [_d(d["sales"]) for d in quarter.get("daily", [])]
    avg_day = (sum(daily[-28:], ZERO) / 28) if daily else ZERO
    weekdays = month.get("weekdays") or []
    best = max(weekdays, key=lambda d: _d(d["sales"]), default=None)
    worst = min(weekdays, key=lambda d: _d(d["sales"]), default=None)
    names = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]

    metrics = {
        "currency": ccy, "sales30": f"{sales:.2f}", "sales90": f"{q_sales:.2f}", "payments30": count,
        "averageSale": t["averageTicket"], "balance": f"{balance:.2f}",
        "refundRate": _pct(refunds, sales), "feeRate": _pct(fees_month, sales) if fees_month else None,
        "topCustomerShare": top_share, "repeatCustomers": t.get("repeatCustomers", 0), "customers": t.get("customers", 0),
        "salesChange": t.get("salesChange"), "daysOfSalesInBalance": float(round(balance / avg_day, 1)) if avg_day else None,
    }

    advice: list[dict] = []

    def add(tone: str, title: str, text: str, *, locked: bool = False) -> None:
        advice.append({"tone": tone, "title": title, "text": text if not locked else "", "locked": locked})

    # Free: the essentials every business should see.
    if count == 0:
        add("info", "Get your first sale", "Share your QR code or a checkout link: every payment lands in your "
                                          "BukkaPay balance at once and shows here.")
    if metrics["refundRate"] is not None and metrics["refundRate"] > 5:
        add("warn", "Refunds are high", f"{metrics['refundRate']}% of sales were refunded this month (healthy shops "
            "stay under 2–3%). Check the products or staff behind them, and make your returns policy clear at the till.")
    if metrics["salesChange"] is not None and metrics["salesChange"] <= -15:
        add("warn", "Sales are down", f"Sales are {abs(metrics['salesChange'])}% lower than the 30 days before. Look at "
            "what changed (prices, stock, opening hours, a competitor) before cutting costs.")
    elif metrics["salesChange"] is not None and metrics["salesChange"] >= 15:
        add("good", "Sales are growing", f"Up {metrics['salesChange']}% on the previous 30 days. Make sure stock and "
            "staff keep up, and keep some of the extra as a buffer rather than spending it all.")
    add("info", "Keep business and personal money apart",
        "Pay yourself a fixed amount from your business balance instead of taking money when you need it: it shows "
        "what the business really earns and keeps your records clean for tax and loans.")
    vat = VAT_THRESHOLDS.get((merchant.country_code or "").upper())
    if vat and q_sales * 4 >= vat * Decimal("0.8"):
        add("warn", "VAT registration may be due", f"At this pace your yearly sales approach {ccy} {vat:,.0f}, where VAT "
            "registration becomes compulsory. Speak to an accountant or SARS before you cross it.")

    # Advanced: cash planning, concentration and timing (plan with advanced insights).
    days_buf = metrics["daysOfSalesInBalance"]
    add("warn" if days_buf is not None and days_buf < 7 else "good" if days_buf and days_buf >= 30 else "info",
        "Cash buffer",
        (f"Your balance covers about {days_buf:g} days of sales. Aim to keep at least one month of running costs aside "
         "(rent, stock, wages) before paying out or spending on growth." if days_buf is not None else
         "Once you have sales, we'll show how many days of trading your balance can carry."), locked=not advanced)
    if top_share is not None:
        add("warn" if top_share >= 30 else "info", "Customer concentration",
            f"Your biggest customer is {top_share}% of this month's sales. Above about 30% one lost customer hurts: "
            "grow your other customers, and agree payment terms in writing with the big one.", locked=not advanced)
    if best and worst and _d(best["sales"]) > 0:
        add("info", "Best and slowest days", f"{names[best['day'] - 1]} bring the most sales and {names[worst['day'] - 1]} "
            "the least. Staff and stock to match, and try a promotion on the slow day.", locked=not advanced)
    if metrics["feeRate"] is not None:
        add("info", "What you pay BukkaPay", f"Fees were {metrics['feeRate']}% of this month's sales. Higher plans lower "
            "the per-payment fee; compare that with the plan price for your volume.", locked=not advanced)
    add("info", "Set money aside for tax", "Move a fixed share of every week's sales (for example 15–25%, depending on "
        "your tax position) out of your spending money, so tax time is never a surprise.", locked=not advanced)

    forecast = None
    if advanced and daily:
        by_weekday: dict[int, list[Decimal]] = {}
        today = datetime.now(UTC).date()
        for i, v in enumerate(daily):
            day = today - timedelta(days=len(daily) - 1 - i)
            by_weekday.setdefault(day.weekday(), []).append(v)
        means = {k: sum(v, ZERO) / len(v) for k, v in by_weekday.items()}
        running, points = balance, []
        for i in range(1, 31):
            day = today + timedelta(days=i)
            running += means.get(day.weekday(), avg_day)
            points.append({"date": day.isoformat(), "sales": f"{means.get(day.weekday(), avg_day):.2f}",
                           "balance": f"{running:.2f}"})
        forecast = {"method": "Average of the same weekday over the last 90 days, before payouts and refunds.",
                    "next30Sales": f"{sum((_d(p['sales']) for p in points), ZERO):.2f}", "points": points}

    return {"metrics": metrics, "advice": advice, "forecast": forecast, "advancedUnlocked": advanced,
            "unlockWith": None if advanced else "advanced_insights"}
