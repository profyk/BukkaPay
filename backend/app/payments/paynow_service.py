"""Paynow collections for Zimbabwe: wallet top-ups and payment-link / contribution payments.

Flow:
1. start_* records a FundingRequest (amount and destination fixed server-side) and asks Paynow to collect:
   express checkout for EcoCash / OneMoney / InnBucks / O'mari (the customer approves on their phone), or
   Paynow's hosted page for cards, Zimswitch and anything else enabled on the integration.
2. Paynow POSTs a status update to /api/webhooks/paynow. We check its hash, then confirm by polling the
   pollurl we stored at initiation (never one supplied in the update) and act on the polled status only.
   The worker also polls pending requests, so a lost update can't strand a payment.
3. Only "Paid" credits, once, with the amount recorded at step 1 (a different amount goes to review).
   "Awaiting Delivery"/"Delivered" (paid but held in Paynow suspense) go to review, never auto-credited.

Ledger:
  top-up:        Dr clearing:paynow:USD  amount   Cr wallet (USD)  amount − fee   Cr deposit fees  fee
  link payment:  Dr clearing:paynow:USD  amount → payment_link_service.settle_link_payment (organiser wallet /
                 merchant, less that product's fee)
The Paynow clearing account is settled against Paynow's settlement report (reconciliation).
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.redis import get_redis
from app.integrations import paynow as pn
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.enums import TransactionType
from app.models.ledger import FundingRequest
from app.models.user import User
from app.models.wallet import Transaction, WalletCard

PROVIDER = "paynow"
COUNTRY = "ZW"
CENT = Decimal("0.01")
MIN_TOPUP = Decimal("1.00")
GIVE_UP_AFTER = timedelta(hours=24)
WEB = "web"  # Paynow's hosted page (cards, Zimswitch…)


def currency() -> str:
    return (get_settings().paynow_currency or "USD").upper()


def result_url() -> str:
    return f"{get_settings().api_base_url.rstrip('/')}/api/webhooks/paynow"


def _phone(raw: str | None) -> str:
    """Zimbabwe mobile number in the local 07XXXXXXXX form Paynow's docs use."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("263"):
        digits = "0" + digits[3:]
    if len(digits) != 10 or not digits.startswith("07"):
        raise ApiError("Enter a Zimbabwe mobile number, e.g. 0771234567")
    return digits


async def provider_live(db: AsyncSession, capability: str) -> bool:
    """Paynow's own switches: provider active, Zimbabwe coverage live for `capability`, code connected."""
    from app.models.platform import PaymentProvider, ProviderCountry

    if pn.mode() == "off":
        return False
    row = (await db.execute(select(ProviderCountry, PaymentProvider)
                            .join(PaymentProvider, PaymentProvider.id == ProviderCountry.provider_id)
                            .where(PaymentProvider.code == PROVIDER, ProviderCountry.country_code == COUNTRY))).first()
    if row is None:
        return False
    cov, prov = row
    return (prov.status == "active" and cov.status == "live" and capability in (cov.capabilities or [])
            and (not cov.currencies or currency() in [c.upper() for c in cov.currencies]))


async def link_options(db: AsyncSession, link) -> dict | None:
    """For the public pay page: the Paynow methods usable for this link now, or None."""
    from app.features import service as features

    if link.currency != currency() or link.destination == "bank" or pn.mode() == "off":
        return None
    if not (await features.evaluate(db, None, "provider.zimbabwe_psp")).available:
        return None
    methods = []
    if await provider_live(db, "collect_mobile_money"):
        methods += [{"value": k, "label": v} for k, v in pn.MOBILE_METHODS.items()]
    if await provider_live(db, "collect_card"):
        methods.append({"value": WEB, "label": "Card or Zimswitch"})
    return {"methods": methods, "test": pn.mode() == "test"} if methods else None


def _capability(method: str) -> str:
    return "collect_card" if method == WEB else "collect_mobile_money"


async def _start(db: AsyncSession, funding: FundingRequest, *, method: str, phone: str | None, email: str | None,
                 info: str, return_url: str) -> dict:
    try:
        if method == WEB:
            data = await pn.initiate_web(reference=funding.reference, amount=funding.amount, info=info,
                                         return_url=return_url, result_url=result_url(), email=email)
        else:
            data = await pn.initiate_mobile(reference=funding.reference, amount=funding.amount, info=info,
                                            return_url=return_url, result_url=result_url(), email=email or "",
                                            phone=_phone(phone), method=method)
    except pn.PaynowUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    except pn.PaynowError as e:
        raise ApiError(f"Paynow: {e}", status_code=502) from e
    funding.provider_reference = data["pollurl"][:200]
    funding.channel = method
    db.add(funding)
    await db.flush()
    if data.get("remoteotpurl"):
        await get_redis().set(f"paynow:otp:{funding.reference}", data["remoteotpurl"], ex=900)
    out = {"reference": funding.reference, "status": "pending", "amount": str(funding.amount),
           "currency": funding.currency, "method": method, "redirectUrl": data.get("browserurl"),
           "instructions": data.get("instructions")}
    if method == "innbucks" and data.get("authorizationcode"):
        code = data["authorizationcode"]
        out["innbucks"] = {"code": code, "expires": data.get("authorizationexpires"),
                           "deepLink": f"com.innbucks.customer://purchase?paymentToken={code}"}
    if data.get("otpreference"):
        out["otpReference"] = data["otpreference"]
        out["needsOtp"] = True
    return out


# ─── wallet top-up ──────────────────────────────────────────────────────────


async def start_topup(db: AsyncSession, user_id, *, amount: str, method: str, phone: str | None,
                      platform: str | None = None) -> dict:
    from app.features import service as features
    from app.network import banking, limits
    from app.wallets import provisioning

    user = await db.get(User, user_id)
    if user is None or user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    if (user.residence_country or "").upper() != COUNTRY:
        raise ApiError("Paynow top-ups are for customers living in Zimbabwe", status_code=403)
    await features.require(db, user, "provider.zimbabwe_psp", platform)
    if method != WEB and method not in pn.MOBILE_METHODS:
        raise ApiError("Choose EcoCash, OneMoney, InnBucks, O'mari or card")
    ccy = currency()
    await banking.require_live(db, provider=PROVIDER, country=COUNTRY, capability=_capability(method), currency=ccy)
    value = posting.parse_amount(amount)
    if value < MIN_TOPUP:
        raise ApiError(f"The minimum top-up is {ccy} {MIN_TOPUP}")
    await limits.check(db, user, "funding", value, currency=ccy, country=COUNTRY)
    wallets = await provisioning.ensure_wallets(db, user, request_card=False)
    target = next((w for w in (wallets.core, wallets.local) if w is not None and w.currency == ccy), None)
    if target is None:
        raise ApiError(f"You need a {ccy} wallet for Paynow top-ups")
    funding = FundingRequest(purpose="wallet_topup", user_id=user.id, wallet_card_id=target.id, provider=PROVIDER,
                             provider_reference="pending", reference="PNW-" + secrets.token_hex(6).upper(),
                             amount=value, currency=ccy, status="pending", credit_currency=ccy)
    return_url = f"{get_settings().app_url.rstrip('/')}/(screens)/top-up?paynow={funding.reference}"
    return await _start(db, funding, method=method, phone=phone or user.phone, email=user.email,
                        info=f"BukkaPay wallet top-up {funding.reference}", return_url=return_url)


async def _credit_topup(db: AsyncSession, funding: FundingRequest) -> None:
    from app.network import fees

    user = await db.get(User, funding.user_id)
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == funding.wallet_card_id)
                               .with_for_update())).scalar_one()
    fee = (await fees.compute(db, "deposit", funding.amount, currency=wallet.currency,
                              country=COUNTRY, method="mobile_money" if funding.channel != WEB else "card")).fee
    credit = funding.amount - fee
    if credit <= 0:
        funding.status, funding.review_reason = "review", "Top-up smaller than the deposit fee"
        return
    legs = [posting.debit(await ledger_accounts.provider_clearing(db, PROVIDER, funding.currency), funding.amount),
            posting.credit(await ledger_accounts.wallet_account(db, wallet), credit)]
    if fee > 0:
        legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_DEPOSIT_FEES", wallet.currency), fee))
    entry = await posting.post(db, kind="paynow_topup", description=f"Paynow top-up {funding.reference}", legs=legs,
                               details={"reference": funding.reference, "method": funding.channel, "fee": str(fee)})
    funding.journal_entry_id, funding.credit_amount = entry.id, credit
    method = pn.MOBILE_METHODS.get(funding.channel or "", "Paynow")
    db.add(Transaction(user_id=user.id, card_id=wallet.id, title=f"Top-up via {method}", category="topup",
                       amount=credit, type=TransactionType.CREDIT, icon="arrow-down-circle", fee_amount=fee))
    await _notify(db, user.id, True, "Money added", f"{wallet.currency} {credit} is in your wallet "
                  f"(top-up of {funding.currency} {funding.amount} via {method}).", funding.reference)


# ─── payment links and contributions (public pay page) ──────────────────────


async def start_link_payment(db: AsyncSession, link_id: str, *, amount: str | None, method: str, phone: str | None,
                             payer_name: str | None, payer_email: str | None) -> dict:
    from app.features import service as features
    from app.services import payment_link_service

    if method != WEB and method not in pn.MOBILE_METHODS:
        raise ApiError("Choose EcoCash, OneMoney, InnBucks, O'mari or card")
    if not (await features.evaluate(db, None, "provider.zimbabwe_psp")).available:
        raise ApiError("Paynow isn't available yet", status_code=503)
    if not await provider_live(db, _capability(method)):
        raise ApiError("Paynow isn't available yet", status_code=503)
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    if link.currency != currency() or link.destination == "bank":
        raise ApiError(f"Paynow can pay {currency()} links only", status_code=409)
    link = await payment_link_service.lock_link(db, link.id)
    value = payment_link_service.validate_link_amount(link, amount)
    name = (payer_name or "").strip()[:120]
    if len(name) < 2:
        raise ApiError("Please enter your name")
    email = (payer_email or "").strip()[:200] or None
    if method != WEB and not email and pn.mode() == "live":
        raise ApiError("Enter your email address: Paynow needs it for mobile payments")
    funding = FundingRequest(purpose="payment_link", payment_link_id=link.id, provider=PROVIDER,
                             provider_reference="pending", reference="PNL-" + secrets.token_hex(6).upper(),
                             amount=value, currency=link.currency, status="pending", payer_name=name,
                             payer_email=email)
    return_url = f"{get_settings().pay_web_url.rstrip('/')}/{link.id}?paynow={funding.reference}"
    return await _start(db, funding, method=method, phone=phone, email=email,
                        info=(link.description or "BukkaPay payment")[:120], return_url=return_url)


async def _settle_link(db: AsyncSession, funding: FundingRequest) -> None:
    from app.services import payment_link_service

    try:
        async with db.begin_nested():
            link = await payment_link_service.lock_link(db, funding.payment_link_id)
            amount = payment_link_service.validate_link_amount(link, str(funding.amount))
            await payment_link_service.settle_link_payment(
                db, link, amount,
                source=posting.debit(await ledger_accounts.provider_clearing(db, PROVIDER, funding.currency), amount),
                method="card" if funding.channel == WEB else (funding.channel or "paynow"),
                payer_name=funding.payer_name, payer_email=funding.payer_email,
                payer_user_id=None, reference=funding.reference)
    except ApiError as e:
        # The payer's money reached Paynow but the link can't take it any more (ended, paid in full…):
        # hold it for a refund instead of losing it.
        funding.status = "review"
        funding.review_reason = f"Paid at Paynow but not settled: {e.message}"[:300]
        return
    funding.credit_amount = funding.amount


# ─── status ─────────────────────────────────────────────────────────────────


async def apply(db: AsyncSession, funding: FundingRequest, polled: dict[str, str]) -> str:
    """Act on a hash-verified status message from the pollurl. Idempotent."""
    if funding.status != "pending":
        return funding.status
    if (polled.get("reference") or "") != funding.reference:
        funding.status, funding.review_reason = "review", "Paynow answered for a different reference"
        return funding.status
    status = (polled.get("status") or "").strip().lower()
    funding.provider_amount = _money(polled.get("amount"))
    if status == pn.PAID:
        if funding.provider_amount is None or abs(funding.provider_amount - funding.amount) > CENT:
            funding.status = "review"
            funding.review_reason = f"Paynow reports {polled.get('amount')} paid, expected {funding.amount}"
            return funding.status
        funding.status, funding.completed_at = "completed", datetime.now(UTC)
        if funding.purpose == "wallet_topup":
            await _credit_topup(db, funding)
        else:
            await _settle_link(db, funding)
        await db.flush()
        return funding.status
    if status in pn.HELD:
        funding.status, funding.review_reason = "review", f"Paynow holds the money ({polled.get('status')})"
    elif status in pn.FAILED:
        funding.status, funding.review_reason = "failed", f"Paynow: {polled.get('status')}"
        if funding.purpose == "wallet_topup":
            await _notify(db, funding.user_id, False, "Top-up didn't go through",
                          f"Your {funding.currency} {funding.amount} top-up was {status}. No money was added.",
                          funding.reference)
    await db.flush()
    return funding.status


def _money(raw: str | None) -> Decimal | None:
    try:
        return Decimal(str(raw)).quantize(CENT) if raw not in (None, "") else None
    except Exception:
        return None


async def refresh(db: AsyncSession, funding: FundingRequest) -> str:
    """Poll Paynow for one pending request (stored pollurl only)."""
    # Only a poll URL Paynow gave us (HTTPS on paynow.co.zw; the local fake outside production in E2E tests).
    if funding.status != "pending" or not pn._is_paynow_url(funding.provider_reference):
        return funding.status
    try:
        polled = await pn.poll(funding.provider_reference)
    except (pn.PaynowError, pn.PaynowUnavailable):
        if datetime.now(UTC) - funding.created_at > GIVE_UP_AFTER:
            funding.status, funding.review_reason = "failed", "No confirmation from Paynow within 24 hours"
            await db.flush()
        return funding.status
    return await apply(db, funding, polled)


async def lock(db: AsyncSession, reference: str) -> FundingRequest | None:
    return (await db.execute(select(FundingRequest).where(FundingRequest.reference == reference,
                                                          FundingRequest.provider == PROVIDER).with_for_update()
                             )).scalar_one_or_none()


async def handle_update(db: AsyncSession, body: str) -> str:
    """Status update POSTed by Paynow: verify the hash, then confirm by polling our stored pollurl."""
    update = pn.verify_update(body)
    if update is None:
        raise ApiError("Invalid signature", status_code=401)
    funding = await lock(db, update.get("reference", ""))
    if funding is None:
        return "ignored"
    if update.get("pollurl") and update["pollurl"] != funding.provider_reference:
        return "ignored"  # not the transaction we started
    return await refresh(db, funding)


async def submit_otp(db: AsyncSession, reference: str, otp: str) -> dict:
    """O'mari: the one-time code the customer received, forwarded to Paynow's remoteotpurl."""
    url = await get_redis().get(f"paynow:otp:{reference}")
    if not url:
        raise ApiError("This code request expired. Start the payment again.", status_code=410)
    if isinstance(url, bytes):
        url = url.decode()
    digits = "".join(ch for ch in otp if ch.isdigit())
    if not 4 <= len(digits) <= 8:
        raise ApiError("Enter the code from your O'mari message")
    try:
        data = await pn.submit_otp(url, digits)
    except pn.PaynowError as e:
        raise ApiError(f"Paynow: {e}", status_code=502) from e
    return {"reference": reference, "status": (data.get("status") or "").lower()}


async def poll_pending(db: AsyncSession, limit: int = 100) -> int:
    """Worker: confirm pending Paynow payments whose status update may have been lost."""
    rows = (await db.execute(select(FundingRequest).where(
        FundingRequest.provider == PROVIDER, FundingRequest.status == "pending",
        FundingRequest.created_at < datetime.now(UTC) - timedelta(minutes=1))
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
            "method": f.channel, "credited": str(f.credit_amount) if f.credit_amount is not None else None}
