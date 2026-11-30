"""Who may open a BukkaPay account, enforced on the server for every sign-up path
(email, Google, Apple; customer app and merchant dashboard).

BukkaPay onboards residents of open countries only (South Africa today). Anyone
can claim to live in South Africa on a form, so residence is backed by checks a
non-resident can't easily fake, layered:

1. Country of residence must be open (pilot/live) - app.network.countries.
2. A mobile number from that country: the country's dial code and a valid local
   mobile number (South Africa: +27 and 9 digits starting 6, 7 or 8).
3. KYC with a document from that country: a South African ID number must be a
   real one (13 digits, valid date of birth, citizenship digit, Luhn check);
   passports are accepted but go to manual review with proof of address.
4. Money in and out only through that country's rails (Yellow Card ZA,
   ZAR bank accounts), so a foreign account can't fund or cash out.

Customers can still sign in while travelling; these rules apply to opening an
account and verifying identity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.core.errors import ApiError


@dataclass(frozen=True)
class MobileRule:
    dial: str           # without +
    nsn_length: int     # national significant number length
    mobile_prefix: str  # regex the NSN must match (mobile ranges)
    example: str


MOBILE_RULES: dict[str, MobileRule] = {
    "ZA": MobileRule("27", 9, r"[678]\d{8}", "082 123 4567"),
    "BW": MobileRule("267", 8, r"7\d{7}", "71 234 567"),
    "ZW": MobileRule("263", 9, r"7\d{8}", "077 123 4567"),
}


def normalize_mobile(country: str | None, phone: str | None, dial_code: str | None = None) -> str:
    """The number in E.164 (+27821234567) if it is a mobile number from `country`, else ApiError.
    Accepts +27 82…, 0027 82…, 082…, 82… with spaces or dashes."""
    c = (country or "").upper()
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        raise ApiError("Enter your mobile number")
    rule = MOBILE_RULES.get(c)
    if rule is None:  # a country without a rule yet: require its dial code and a plausible length
        dial = re.sub(r"\D", "", dial_code or "")
        if dial and digits.startswith(dial) and 6 <= len(digits) - len(dial) <= 12:
            return "+" + digits
        if dial and 6 <= len(digits.lstrip("0")) <= 12 and not digits.startswith(dial):
            return "+" + dial + digits.lstrip("0")
        raise ApiError("Enter a valid mobile number for your country")
    if digits.startswith("00" + rule.dial):
        digits = digits[2:]
    if digits.startswith(rule.dial) and len(digits) == len(rule.dial) + rule.nsn_length:
        nsn = digits[len(rule.dial):]
    elif digits.startswith("0") and len(digits) == rule.nsn_length + 1:
        nsn = digits[1:]
    elif len(digits) == rule.nsn_length:
        nsn = digits
    else:
        raise ApiError(f"Use a mobile number from your country of residence (+{rule.dial} {rule.example})")
    if not re.fullmatch(rule.mobile_prefix, nsn):
        raise ApiError(f"Use a mobile number from your country of residence (+{rule.dial} {rule.example})")
    return f"+{rule.dial}{nsn}"


def _luhn_ok(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def validate_sa_id(number: str) -> str:
    """A South African ID number: YYMMDD SSSS C A Z - valid date, citizenship 0/1, Luhn check digit."""
    n = re.sub(r"\D", "", number or "")
    if len(n) != 13:
        raise ApiError("A South African ID number has 13 digits")
    yy, mm, dd = int(n[0:2]), int(n[2:4]), int(n[4:6])
    today = date.today()
    year = 2000 + yy if 2000 + yy <= today.year else 1900 + yy
    try:
        born = date(year, mm, dd)
    except ValueError as e:
        raise ApiError("That South African ID number has an invalid date of birth") from e
    if born > today or (today.year - born.year) > 120:
        raise ApiError("That South African ID number has an invalid date of birth")
    if n[10] not in "01":
        raise ApiError("That South African ID number isn't valid")
    if not _luhn_ok(n):
        raise ApiError("That South African ID number isn't valid (check digit)")
    return n


def age_from_sa_id(number: str) -> int:
    n = validate_sa_id(number)
    today = date.today()
    yy = int(n[0:2])
    year = 2000 + yy if 2000 + yy <= today.year else 1900 + yy
    born = date(year, int(n[2:4]), int(n[4:6]))
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


MIN_AGE = 18


def check_kyc_document(country: str | None, document_type: str, document_number: str) -> tuple[str, bool]:
    """(clean number, needs_manual_review). South African residents verify with a real SA ID
    (18+), or a passport that always goes to manual review with proof of address."""
    c = (country or "").upper()
    doc = (document_type or "").lower()
    if c == "ZA" and doc == "national_id":
        number = validate_sa_id(document_number)
        if age_from_sa_id(number) < MIN_AGE:
            raise ApiError("You must be 18 or older to open a BukkaPay account")
        return number, False
    # Identity is verified with a national ID or a passport only (no driver's licences), everywhere.
    if doc not in ("national_id", "passport"):
        raise ApiError("Verify with your South African ID or a passport" if c == "ZA"
                       else "Verify with your national ID or a passport")
    return re.sub(r"\s+", "", document_number or ""), doc == "passport"
