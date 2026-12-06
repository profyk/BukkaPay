"""Card top-ups across Southern Africa: a customer adds money to their wallet with a debit or credit card.

One flow for every country; the acquirer is chosen by the customer's country of residence
(app.integrations.card_acquirers: Stitch in South Africa, DPO Pay in Botswana, Namibia, Zambia,
Mozambique, Lesotho, Eswatini, Malawi and Angola). The card is charged in the customer's local wallet
currency where they have a local wallet and the acquirer supports it, otherwise in USD into the core wallet.

Flow
1. start(): checks (KYC approved, country live for `collect_card`, limits, card velocity), records a
   FundingRequest with the amount and wallet fixed server-side, opens the acquirer's hosted page.
2. The customer pays there (3-D Secure). A notification or the browser return only triggers refresh(),
   which asks the acquirer for the result server-to-server; the worker also polls pending top-ups.
3. Paid, same amount and currency → fraud checks → credit once. Anything odd goes to `review` and is
   never credited automatically (Admin → card top-ups: credit or refund).

Fraud controls (CARD_TOPUP_* settings)
  * KYC must be approved: cards are only accepted from verified customers.
  * Daily card top-up cap in USD terms, lower while the customer has no card older than
    CARD_TOPUP_NEW_CARD_DAYS.
  * Cardholder name must match the customer's verified name (else review).
  * At most CARD_TOPUP_MAX_CARDS_30D different cards per 30 days (else review).
  * Hold: card-funded money can be spent at once (card, QR, merchants) but can't leave BukkaPay
    (withdraw, cash-out, send, send abroad, claim links) for 24 h, or 72 h on a new card.
    app.ledger.funds.require(outbound=True) enforces it.
  * Chargebacks claw back from the wallet, flag it, and book any shortfall as a loss.

Ledger
  credit:      Dr clearing:<acquirer>:<CCY>  amount   Cr wallet  amount − fee   Cr revenue:deposit_fees  fee
  settlement:  Dr treasury:local_bank:<CCY>  net      Dr expense:rail_fees  acquirer fee
               Cr clearing:<acquirer>:<CCY>  gross     (the acquirer pays into the safeguarding trust account)
  chargeback:  Dr wallet  what's there   Dr expense:chargebacks  the rest   Cr clearing:<acquirer>:<CCY>  amount
"""
from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.integrations import card_acquirers as acq
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.enums import KycStatus, TransactionType
from app.models.ledger import FundingRequest, JournalEntry
from app.models.user import User
from app.models.wallet import Transaction, WalletCard

PROVIDERS = tuple(sorted(acq.ALL_ACQUIRERS))
CAPABILITY = "collect_card"
GIVE_UP_AFTER = timedelta(hours=2)  # a hosted checkout left unpaid this long is failed
# Minimum top-up per currency (roughly USD 1–5).
MINIMUM = {"USD": Decimal("5"), "ZAR": Decimal("50"), "BWP": Decimal("50"), "NAD": Decimal("50"),
           "LSL": Decimal("50"), "SZL": Decimal("50"), "ZMW": Decimal("100"), "MZN": Decimal("300"),
           "MWK": Decimal("5000"), "AOA": Decimal("3000"), "KES": Decimal("500"), "UGX": Decimal("20000"),
           "TZS": Decimal("15000"), "RWF": Decimal("7000"), "GHS": Decimal("70"), "NGN": Decimal("8000"),
           "XOF": Decimal("3000"), "ETB": Decimal("600"), "MUR": Decimal("250")}
# Only for the velocity caps when the FX feed has no rate: deliberately rounded down (stricter caps).
_FALLBACK_PER_USD = {"ZAR": Decimal("17"), "NAD": Decimal("17"), "LSL": Decimal("17"), "SZL": Decimal("17"),
                     "BWP": Decimal("13"), "ZMW": Decimal("20"), "MZN": Decimal("60"), "MWK": Decimal("1700"),
                     "AOA": Decimal("850"), "KES": Decimal("120"), "UGX": Decimal("3400"), "TZS": Decimal("2400"),
                     "RWF": Decimal("1300"), "GHS": Decimal("12"), "NGN": Decimal("1400"), "XOF": Decimal("540"),
                     "ETB": Decimal("110"), "MUR": Decimal("42")}


# ─── helpers ────────────────────────────────────────────────────────────────


async def _to_usd(amount: Decimal, currency: str) -> Decimal:
    if currency == "USD":
        return amount
    from app.services import fx_feed

    cached = await fx_feed.cached_mids()
    per_usd = (cached or {}).get("mids", {}).get(currency) or _FALLBACK_PER_USD.get(currency)
    if not per_usd:
        raise ApiError(f"Card top-ups in {currency} aren't available yet", status_code=403)
    return (amount / Decimal(per_usd)).quantize(Decimal("0.01"))


def _tokens(name: str | None) -> set[str]:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return {t for t in re.split(r"[^a-z]+", s) if len(t) >= 2}


def name_matches(holder: str | None, verified: str | None) -> bool:
    """The cardholder name shares at least one full name part (usually the surname) with the verified
    name. Cards often carry initials ("T MOYO"), so one shared part of 2+ letters is enough."""
    if not holder or not verified:
        return False
    return bool(_tokens(holder) & _tokens(verified))


async def card_fee(db: AsyncSession, amount: Decimal, currency: str, country: str | None) -> Decimal:
    """The admin's `deposit`/`card` fee rule if there is one, else CARD_TOPUP_FEE_PERCENT (acquirer cost)."""
    from app.network import fees

    rule = (await fees.compute(db, "deposit", amount, currency=currency, country=country, method="card")).fee
    if rule > 0:
        return rule
    pct = get_settings().card_topup_fee_percent
    return (amount * pct / 100).quantize(Decimal("0.01")) if pct > 0 else Decimal(0)


async def _fundings(db: AsyncSession, user_id, *, since: datetime, statuses=("completed",)):
    return (await db.execute(select(FundingRequest).where(
        FundingRequest.user_id == user_id, FundingRequest.provider.in_(PROVIDERS + ("sandbox",)),
        FundingRequest.channel == "card", FundingRequest.status.in_(statuses),
        FundingRequest.created_at >= since))).scalars().all()


async def _has_established_card(db: AsyncSession, user_id) -> bool:
    cutoff = datetime.now(UTC) - timedelta(days=get_settings().card_topup_new_card_days)
    n = (await db.execute(select(func.count()).select_from(FundingRequest).where(
        FundingRequest.user_id == user_id, FundingRequest.channel == "card",
        FundingRequest.provider.in_(PROVIDERS + ("sandbox",)), FundingRequest.status == "completed",
        FundingRequest.completed_at < cutoff))).scalar_one()
    return n > 0


async def _target(db: AsyncSession, user: User) -> tuple[str, str, WalletCard]:
    """(acquirer code, charge currency, wallet to credit) for this customer: the first acquirer live in their
    country that takes their local wallet currency, else USD into the core wallet."""
    from app.wallets import provisioning

    if not acq.candidates(user.residence_country):
        raise ApiError("Card top-ups aren't available in your country yet", status_code=403)
    wallets = await provisioning.ensure_wallets(db, user, request_card=False)
    if wallets.local is not None:
        code = await acq.pick(db, user.residence_country, wallets.local.currency)
        if code:
            return code, wallets.local.currency, wallets.local
    code = await acq.pick(db, user.residence_country, "USD")
    if code:
        return code, "USD", wallets.core
    raise ApiError("Card top-ups aren't available in your country yet", status_code=403)


async def options(db: AsyncSession, user: User) -> dict:
    """What the app shows on the Add money screen."""
    out: dict = {"available": False, "provider": None, "currency": None, "minimum": None, "dailyLimitUsd": None,
                 "holdHours": None, "feePercent": None}
    if acq.mode() == "off":
        return out
    try:
        code, ccy, _ = await _target(db, user)
    except ApiError:
        return out
    s = get_settings()
    established = await _has_established_card(db, user.id)
    sample = Decimal("100")
    fee = await card_fee(db, sample, ccy, user.residence_country)
    out.update(available=user.kyc_status == KycStatus.APPROVED, needsKyc=user.kyc_status != KycStatus.APPROVED,
               provider=acq.NAMES.get(code, code), currency=ccy, minimum=str(MINIMUM.get(ccy, Decimal("10"))),
               dailyLimitUsd=str(s.card_topup_daily_usd if established else s.card_topup_new_card_daily_usd),
               holdHours=s.card_topup_hold_hours if established else s.card_topup_hold_hours_new_card,
               feePercent=str((fee / sample * 100).quantize(Decimal("0.01"))))
    return out


# ─── start ──────────────────────────────────────────────────────────────────


async def start(db: AsyncSession, user_id, *, amount: str, platform: str | None = None) -> dict:
    from app.network import limits

    s = get_settings()
    user = await db.get(User, user_id)
    if user is None or user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    if user.kyc_status != KycStatus.APPROVED:
        raise ApiError("Verify your ID before adding money by card", status_code=403)
    code, ccy, wallet = await _target(db, user)
    if wallet.frozen or wallet.blocked or wallet.flagged:
        raise ApiError("This wallet is restricted", status_code=403)
    value = posting.parse_amount(amount)
    minimum = MINIMUM.get(ccy, Decimal("10"))
    if value < minimum:
        raise ApiError(f"The minimum card top-up is {ccy} {minimum}")
    await limits.check(db, user, "funding", value, currency=ccy, country=user.residence_country)

    # Velocity: card top-ups today (completed or still open) in USD terms.
    day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today = await _fundings(db, user.id, since=day_start, statuses=("completed", "pending", "review"))
    used = Decimal(0)
    for f in today:
        used += await _to_usd(f.amount, f.currency)
    cap = s.card_topup_daily_usd if await _has_established_card(db, user.id) else s.card_topup_new_card_daily_usd
    if used + await _to_usd(value, ccy) > cap:
        raise ApiError(f"That's above your daily card top-up limit (about USD {cap}). "
                       "Try a smaller amount, or add money by bank transfer.", status_code=403)

    try:
        client = acq.client(code)
    except acq.AcquirerUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    funding = FundingRequest(purpose="wallet_topup", user_id=user.id, wallet_card_id=wallet.id,
                             provider="sandbox" if acq.mode() == "sandbox" else code, provider_reference="pending",
                             reference="CTU-" + secrets.token_hex(6).upper(), amount=value, currency=ccy,
                             status="pending", channel="card", credit_currency=wallet.currency)
    db.add(funding)
    await db.flush()
    base = s.api_base_url.rstrip("/")
    first, _, last = (user.kyc_full_name or user.name or "").partition(" ")
    try:
        checkout = await client.create_checkout(
            reference=funding.reference, amount=value, currency=ccy,
            description=f"BukkaPay wallet top-up {funding.reference}",
            customer={"email": user.email, "first_name": first, "last_name": last, "country": user.residence_country},
            return_url=f"{base}/api/card-topup/return?ref={funding.reference}",
            notify_url=f"{base}/api/webhooks/card-topup/{code}?ref={funding.reference}")
    except acq.AcquirerUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    except acq.AcquirerError as e:
        raise ApiError(f"{acq.NAMES.get(code, code)}: {e}", status_code=502) from e
    funding.provider_reference = checkout.checkout_id[:200]
    await db.flush()
    return {**status_dict(funding), "redirectUrl": checkout.url, "provider": acq.NAMES.get(code, code)}


# ─── result ─────────────────────────────────────────────────────────────────


async def lock(db: AsyncSession, reference: str) -> FundingRequest | None:
    return (await db.execute(select(FundingRequest).where(
        FundingRequest.reference == reference, FundingRequest.channel == "card")
        .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()


def _client_for(f: FundingRequest):
    code = f.provider if f.provider != "sandbox" else "sandbox"
    if code == "sandbox":
        if acq.mode() != "sandbox":
            raise acq.AcquirerUnavailable("sandbox top-up outside sandbox mode")
        return acq.SandboxAcquirer()
    return acq.client(code)


async def refresh(db: AsyncSession, f: FundingRequest) -> str:
    """Ask the acquirer and act on its answer. Safe to call any number of times (row lock + status)."""
    if f.status != "pending" or f.provider_reference == "pending":
        return f.status
    try:
        result = await _client_for(f).fetch(f.provider_reference)
    except (acq.AcquirerUnavailable, acq.AcquirerError):
        return f.status  # unknown: try again later, never guess
    return await apply(db, f, result)


async def apply(db: AsyncSession, f: FundingRequest, r: acq.CardResult) -> str:
    if f.status != "pending":
        return f.status
    if r.status == "pending":
        if f.created_at and f.created_at < datetime.now(UTC) - GIVE_UP_AFTER:
            f.status, f.review_reason = "failed", "Checkout expired unpaid"
        return f.status
    if r.status == "failed":
        f.status, f.review_reason = "failed", (r.reason or "Card payment not completed")[:500]
        await _notify(db, f.user_id, False, "Card top-up not completed",
                      f"Your {f.currency} {f.amount} card top-up didn't go through. Nothing was taken.", f.reference)
        return f.status

    f.provider_amount = r.amount
    f.card_last4, f.card_brand = (r.last4 or None), (r.brand or None)
    f.cardholder_name, f.card_fingerprint = (r.holder_name or "")[:200] or None, acq.fingerprint_of(r)
    if r.amount is None or posting.money(r.amount) != f.amount or (r.currency or f.currency).upper() != f.currency:
        return _to_review(f, f"Acquirer reported {r.currency} {r.amount}, expected {f.currency} {f.amount}")

    user = await db.get(User, f.user_id)
    if user is None:  # can't happen (FK RESTRICT); never credit money without its account
        return _to_review(f, "The account for this top-up wasn't found")
    if not name_matches(r.holder_name, user.kyc_full_name or user.name):
        return _to_review(f, f"Cardholder name '{r.holder_name}' doesn't match the verified name")
    month = await _fundings(db, user.id, since=datetime.now(UTC) - timedelta(days=30))
    cards = {x.card_fingerprint for x in month if x.card_fingerprint} | ({f.card_fingerprint} if f.card_fingerprint else set())
    if len(cards) > get_settings().card_topup_max_cards_30d:
        return _to_review(f, f"{len(cards)} different cards in 30 days")
    await _credit(db, f, user)
    return f.status


def _to_review(f: FundingRequest, reason: str) -> str:
    f.status, f.review_reason = "review", reason[:500]
    return f.status


async def _is_new_card(db: AsyncSession, f: FundingRequest) -> bool:
    if not f.card_fingerprint:
        return True
    cutoff = datetime.now(UTC) - timedelta(days=get_settings().card_topup_new_card_days)
    n = (await db.execute(select(func.count()).select_from(FundingRequest).where(
        FundingRequest.user_id == f.user_id, FundingRequest.card_fingerprint == f.card_fingerprint,
        FundingRequest.status == "completed", FundingRequest.completed_at < cutoff))).scalar_one()
    return n == 0


def _clearing_code(f: FundingRequest) -> str:
    return f.provider  # clearing:<acquirer>:<CCY>; "sandbox" stays separate from real acquirers


async def _credit(db: AsyncSession, f: FundingRequest, user: User) -> None:
    s = get_settings()
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == f.wallet_card_id)
                               .with_for_update())).scalar_one()
    fee = await card_fee(db, f.amount, f.currency, user.residence_country)
    credit = f.amount - fee
    if credit <= 0:
        _to_review(f, "Top-up smaller than the card fee")
        return
    legs = [posting.debit(await ledger_accounts.provider_clearing(db, _clearing_code(f), f.currency), f.amount),
            posting.credit(await ledger_accounts.wallet_account(db, wallet), credit)]
    if fee > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_DEPOSIT_FEES", f.currency), fee))
    entry = await posting.post(db, kind="card_topup", description=f"Card top-up {f.reference}", legs=legs,
                               details={"reference": f.reference, "acquirer": f.provider, "fee": str(fee),
                                        "card": f"{f.card_brand or 'card'} ••{f.card_last4 or '????'}"})
    hours = s.card_topup_hold_hours_new_card if await _is_new_card(db, f) else s.card_topup_hold_hours
    now = datetime.now(UTC)
    f.status, f.journal_entry_id, f.credit_amount, f.completed_at = "completed", entry.id, credit, now
    f.funds_available_at = now + timedelta(hours=hours)
    db.add(Transaction(user_id=user.id, card_id=wallet.id, title=f"Card top-up ••{f.card_last4 or ''}".strip(),
                       category="topup", amount=credit, type=TransactionType.CREDIT, icon="card", fee_amount=fee))
    await _notify(db, user.id, True, "Money added",
                  f"{f.currency} {credit} is in your wallet. You can spend it now; sending it out of BukkaPay "
                  f"opens after {hours} hours.", f.reference)
    await db.flush()


# ─── holds ──────────────────────────────────────────────────────────────────


async def held_amount(db: AsyncSession, card: WalletCard) -> Decimal:
    """Card-funded money in this wallet that can't leave BukkaPay yet."""
    total = (await db.execute(select(func.coalesce(func.sum(FundingRequest.credit_amount), 0)).where(
        FundingRequest.wallet_card_id == card.id, FundingRequest.channel == "card",
        FundingRequest.status == "completed", FundingRequest.funds_available_at > datetime.now(UTC)))).scalar_one()
    return Decimal(total or 0)


# ─── admin: review, chargebacks, settlement ─────────────────────────────────


async def decide_review(db: AsyncSession, reference: str, *, decision: str, note: str | None) -> FundingRequest:
    f = await lock(db, reference)
    if f is None:
        raise ApiError("Card top-up not found", status_code=404)
    if f.status != "review":
        raise ApiError(f"This top-up is {f.status}, not in review", status_code=409)
    if decision == "credit":
        user = await db.get(User, f.user_id)
        if user is None:
            raise ApiError("The account for this top-up wasn't found", status_code=409)
        f.status = "pending"  # _credit re-checks nothing it already checked; it only books
        await _credit(db, f, user)
        if f.status != "completed":
            raise ApiError(f.review_reason or "Couldn't credit", status_code=409)
    elif decision == "refund":
        try:
            ref = await _client_for(f).refund(f.provider_reference, f.amount, f.currency, note or "Refused at review")
        except (acq.AcquirerUnavailable, acq.AcquirerError) as e:
            raise ApiError(f"The refund didn't go through: {e}", status_code=502) from e
        f.status, f.review_reason = "refunded", f"{f.review_reason} | refunded {ref}: {note or ''}"[:500]
        await _notify(db, f.user_id, False, "Card top-up refunded",
                      f"We couldn't accept your {f.currency} {f.amount} card top-up and refunded it to your card.",
                      f.reference)
    else:
        raise ApiError("decision must be credit or refund")
    await db.flush()
    return f


async def chargeback(db: AsyncSession, reference: str, *, amount: str | None, reason: str | None) -> dict:
    """The cardholder's bank reversed the payment. Take it back from the wallet, flag the wallet, book any
    shortfall as a loss. Idempotent per top-up."""
    from app.ledger import funds

    f = await lock(db, reference)
    if f is None:
        raise ApiError("Card top-up not found", status_code=404)
    if f.status == "charged_back":
        return status_dict(f)
    if f.status != "completed":
        raise ApiError(f"Only a completed top-up can be charged back (this one is {f.status})", status_code=409)
    value = posting.parse_amount(amount) if amount else f.amount
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == f.wallet_card_id))).scalar_one()
    available = max(Decimal(0), await funds.available(db, wallet))
    from_wallet = min(available, value)
    loss = value - from_wallet
    legs = [posting.credit(await ledger_accounts.provider_clearing(db, _clearing_code(f), f.currency), value)]
    if from_wallet > 0:
        legs.append(posting.debit(await ledger_accounts.wallet_account(db, wallet), from_wallet))
    if loss > 0:
        legs.append(posting.debit(await chart.sys_account(db, "SYS_EXPENSE_CHARGEBACKS", f.currency), loss))
    await posting.post(db, kind="card_topup_chargeback", description=f"Chargeback on card top-up {f.reference}",
                       legs=legs, details={"reference": f.reference, "fromWallet": str(from_wallet),
                                           "loss": str(loss), "reason": reason})
    f.status, f.review_reason = "charged_back", f"Chargeback: {reason or 'no reason given'}"[:500]
    wallet.flagged = True
    if from_wallet > 0:
        db.add(Transaction(user_id=f.user_id, card_id=wallet.id, title="Card top-up reversed (chargeback)",
                           category="adjustment", amount=from_wallet, type=TransactionType.DEBIT, icon="card"))
    await _notify(db, f.user_id, False, "Card top-up reversed",
                  f"Your bank reversed the {f.currency} {value} card top-up {f.reference}. We've taken it back "
                  "and paused this wallet while we check. Contact support if this wasn't you.", f.reference)
    await db.flush()
    return {**status_dict(f), "fromWallet": str(from_wallet), "loss": str(loss)}


async def record_settlement(db: AsyncSession, *, acquirer: str, currency: str, gross: str, fee: str,
                            statement_reference: str) -> JournalEntry:
    """The acquirer paid card top-ups into the safeguarding trust account (Access Bank). Moves the money
    from the acquirer clearing account into the local bank treasury account. One posting per statement."""
    if acquirer not in PROVIDERS + ("stitch", "sandbox"):  # stitch = Instant EFT, paid straight into the account
        raise ApiError(f"Unknown acquirer {acquirer}")
    ccy = currency.upper()
    g, fe = posting.parse_amount(gross, field="gross"), posting.money(fee or "0")
    if fe < 0 or fe >= g:
        raise ApiError("The fee must be at least 0 and below the gross amount")
    ref = statement_reference.strip()[:120]
    if not ref:
        raise ApiError("Enter the settlement statement reference")
    existing = (await db.execute(select(JournalEntry).where(
        JournalEntry.kind == "card_topup_settlement",
        JournalEntry.details["statement"].astext == f"{acquirer}:{ref}"))).scalar_one_or_none()
    if existing is not None:
        raise ApiError("This settlement statement is already recorded", status_code=409)
    legs = [posting.debit(await chart.sys_account(db, "SYS_TREASURY_LOCAL_BANK", ccy), g - fe),
            posting.credit(await ledger_accounts.provider_clearing(db, acquirer, ccy), g)]
    if fe > 0:
        legs.append(posting.debit(await chart.sys_account(db, "SYS_EXPENSE_RAIL_FEES", ccy), fe))
    return await posting.post(db, kind="card_topup_settlement",
                              description=f"{acq.NAMES.get(acquirer, acquirer)} settlement {ref} into trust account",
                              legs=legs, details={"statement": f"{acquirer}:{ref}", "gross": str(g), "fee": str(fe)})


# ─── worker, notifications, output ──────────────────────────────────────────


async def poll_pending(db: AsyncSession, limit: int = 100) -> int:
    rows = (await db.execute(select(FundingRequest).where(
        FundingRequest.channel == "card", FundingRequest.provider.in_(PROVIDERS + ("sandbox",)),
        FundingRequest.status == "pending", FundingRequest.created_at < datetime.now(UTC) - timedelta(minutes=1))
        .order_by(FundingRequest.created_at).limit(limit).with_for_update(skip_locked=True))).scalars().all()
    for f in rows:
        await refresh(db, f)
    return len(rows)


async def _notify(db: AsyncSession, user_id, ok: bool, title: str, message: str, ref: str) -> None:
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, user_id, NotificationType.SUCCESS if ok else NotificationType.ERROR, title, message,
        related_id=ref, related_type="transfer")


def status_dict(f: FundingRequest) -> dict:
    return {"reference": f.reference, "status": f.status, "amount": str(f.amount), "currency": f.currency,
            "credited": str(f.credit_amount) if f.credit_amount is not None else None,
            "card": f"{f.card_brand or 'card'} ••{f.card_last4}" if f.card_last4 else None,
            "availableToSendAt": f.funds_available_at.isoformat() if f.funds_available_at else None}
