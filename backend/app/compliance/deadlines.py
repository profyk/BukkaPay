"""Reporting deadlines in South African business days (no Saturdays, Sundays or public holidays).

* STR / SAR (FICA s29, MLTFC regulation 24(3)): as soon as possible, no later than 15 days excluding Saturdays,
  Sundays and public holidays after becoming aware (FIC Guidance Note 4B).
* CTR (FICA s28, regulation 24(4)): as soon as possible, no later than three days after becoming aware
  (Guidance Note 5C; the FIC FAQ reads "three business days"). The earlier reading is used: 3 calendar days.
* TPR (s28A): no deadline is computed here — set it from FIC Guidance Note 6A when filing one.
* POPIA s23–s25 requests: 30 days (BukkaPay's privacy policy commits to this).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache

# South African Standard Time: UTC+2 all year (no daylight saving), so a fixed offset is exact.
SAST = timezone(timedelta(hours=2), "SAST")


def _easter(year: int) -> date:
    """Western Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = ((h + l_ - 7 * m + 114) % 31) + 1
    return date(year, month, day)


@lru_cache(maxsize=64)
def public_holidays(year: int) -> frozenset[date]:
    """Public Holidays Act 36 of 1994: the fixed days, Good Friday and Family Day; a holiday on a Sunday makes the
    Monday a holiday. (Ad-hoc holidays declared by the President are added in EXTRA.)"""
    fixed = [date(year, 1, 1), date(year, 3, 21), date(year, 4, 27), date(year, 5, 1), date(year, 6, 16),
             date(year, 8, 9), date(year, 9, 24), date(year, 12, 16), date(year, 12, 25), date(year, 12, 26)]
    days = set(fixed)
    for d in fixed:
        if d.weekday() == 6:
            days.add(d + timedelta(days=1))
    easter = _easter(year)
    days |= {easter - timedelta(days=2), easter + timedelta(days=1)}
    days |= {d for d in EXTRA if d.year == year}
    return frozenset(days)


# Once-off public holidays declared by the President (e.g. election days); add them as they are gazetted.
EXTRA: set[date] = {date(2024, 5, 29)}


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in public_holidays(d.year)


def add_business_days(start: datetime, n: int) -> datetime:
    """The end of the n-th business day after `start` (in South African time)."""
    d = start.astimezone(SAST).date()
    left = n
    while left > 0:
        d += timedelta(days=1)
        if is_business_day(d):
            left -= 1
    return datetime.combine(d, time(23, 59, 59), SAST)


def due_for(report_type: str | None, aware_at: datetime) -> datetime | None:
    if report_type in ("STR", "SAR"):
        return add_business_days(aware_at, 15)
    if report_type == "CTR":
        end = (aware_at.astimezone(SAST) + timedelta(days=3)).date()
        return datetime.combine(end, time(23, 59, 59), SAST)
    return None
