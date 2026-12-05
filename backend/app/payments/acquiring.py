"""Card checkout for payment links (payers abroad: GBP, USD, EUR …).

A hosted checkout: the payer is sent to the acquirer's page, so card numbers
never touch BukkaPay. The acquirer confirms by a signed webhook; we then book
the payment (acquirer clearing -> FX -> the link creator's wallet).

Modes (ACQUIRER_ENV):
  sandbox  development / tests: no real card; the pay page offers "Simulate
           payment" (only on a non-production API).
  live     the Southern Africa card acquirers (app.integrations.card_acquirers):
           the link owner's country picks the acquirer (Stitch in South Africa,
           DPO Pay in Botswana and the region) and its coverage must be live for
           `collect_card` in the link's currency. The payer goes to the
           acquirer's page; we confirm with the acquirer server-to-server.
  off      production default: the card option is hidden, and payers use a
           BukkaPay wallet or Instant EFT instead.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.ledger import accounts as ledger_accounts
from app.ledger import posting
from app.models.payment_link import LinkCheckout, PaymentLink


def mode() -> str:
    s = get_settings()
    env = (getattr(s, "acquirer_env", None) or ("off" if s.is_production else "sandbox")).lower()
    if env == "sandbox" and s.is_production:
        return "off"  # never fake card payments in production
    if env == "live":
        from app.integrations import card_acquirers

        return "live" if card_acquirers.mode() == "live" else "off"
    return env if env in ("sandbox", "off") else "off"


def clearing_code(provider: str) -> str:
    """Card money waits in clearing:<acquirer>:<CCY> until the acquirer settles into the trust account; the same
    account as card top-ups, so one settlement statement clears both (app.payments.card_topup.record_settlement)."""
    from app.integrations import card_acquirers

    return provider if provider in set(card_acquirers.COUNTRY_ACQUIRER.values()) else f"acquirer_{provider}"


def currency_supported(currency: str) -> bool:
    if mode() != "live":
        return True
    from app.integrations import card_acquirers

    return any(currency.upper() in c for c in card_acquirers.ACQUIRER_CURRENCIES.values())


def available() -> bool:
    return mode() != "off"


def _secret() -> bytes:
    s = get_settings()
    return (getattr(s, "acquirer_webhook_secret", None) or s.secret_key or "dev-acquirer").encode()


def sign(body: bytes) -> str:
    return hmac.new(_secret(), body, hashlib.sha256).hexdigest()


def verify(body: bytes, signature: str | None) -> bool:
    return bool(signature) and hmac.compare_digest(sign(body), signature)


async def start(db: AsyncSession, link: PaymentLink, amount: Decimal, *, payer_name: str | None,
                payer_email: str | None) -> LinkCheckout:
    if not available():
        raise ApiError("Card payments aren't available for this link yet. Pay with a BukkaPay wallet instead.",
                       status_code=503)
    if mode() == "live":
        return await _start_live(db, link, amount, payer_name=payer_name, payer_email=payer_email)
    co = LinkCheckout(payment_link_id=link.id, amount=amount, currency=link.currency, provider=mode(),
                      reference="CHK-" + secrets.token_hex(6).upper(), status="pending",
                      payer_name=(payer_name or "")[:120] or None, payer_email=(payer_email or "")[:200] or None)
    db.add(co)
    await db.flush()
    return co


async def _start_live(db: AsyncSession, link: PaymentLink, amount: Decimal, *, payer_name: str | None,
                      payer_email: str | None) -> LinkCheckout:
    from app.integrations import card_acquirers as acq
    from app.models.user import User
    from app.network import banking
    from app.services import payment_link_service

    owner = await db.get(User, link.sender_id)
    country = owner.residence_country if owner else None
    code = acq.acquirer_for(country)
    if code is None or link.currency not in acq.ACQUIRER_CURRENCIES.get(code, set()):
        raise ApiError("Card payments aren't available for this link yet. Pay with a BukkaPay wallet instead.",
                       status_code=503)
    await banking.require_live(db, provider=code, country=country, capability="collect_card", currency=link.currency)
    co = LinkCheckout(payment_link_id=link.id, amount=amount, currency=link.currency, provider=code,
                      reference="CHK-" + secrets.token_hex(6).upper(), status="pending",
                      payer_name=(payer_name or "")[:120] or None, payer_email=(payer_email or "")[:200] or None)
    db.add(co)
    await db.flush()
    first, _, last = (payer_name or "").strip().partition(" ")
    base = get_settings().api_base_url.rstrip("/")
    try:
        checkout = await acq.client(code).create_checkout(
            reference=co.reference, amount=amount, currency=link.currency,
            description=f"Payment to {link.business_name or 'a BukkaPay user'} ({co.reference})",
            customer={"email": payer_email or "", "first_name": first, "last_name": last, "country": country},
            return_url=f"{payment_link_service.payment_url(link.id)}?checkout={co.reference}",
            notify_url=f"{base}/api/webhooks/acquirer/{code}?ref={co.reference}")
    except acq.AcquirerUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    except acq.AcquirerError as e:
        raise ApiError(f"{acq.NAMES.get(code, code)}: {e}", status_code=502) from e
    co.provider_reference = checkout.checkout_id[:120]
    co.redirect_url = checkout.url
    await db.flush()
    return co


async def refresh_live(db: AsyncSession, reference: str) -> str:
    """Ask the acquirer about a live checkout and book it if paid (same amount and currency only)."""
    from app.integrations import card_acquirers as acq

    co = (await db.execute(select(LinkCheckout).where(LinkCheckout.reference == reference).with_for_update())
          ).scalar_one_or_none()
    if co is None or co.status != "pending" or not co.provider_reference:
        return co.status if co else "not_found"
    if co.provider not in set(acq.COUNTRY_ACQUIRER.values()):
        return co.status
    try:
        r = await acq.client(co.provider).fetch(co.provider_reference)
    except (acq.AcquirerUnavailable, acq.AcquirerError):
        return co.status  # unknown: ask again later
    if r.status == "pending":
        return co.status
    ok = (r.status == "paid" and r.amount is not None and posting.money(r.amount) == co.amount
          and (r.currency or co.currency).upper() == co.currency)
    if r.status == "paid" and not ok:
        return co.status  # paid but different: never auto-book; reconciliation resolves it
    return await complete(db, reference, paid=r.status == "paid", provider_reference=co.provider_reference)


async def complete(db: AsyncSession, reference: str, *, paid: bool, provider_reference: str | None = None) -> str:
    """Book a confirmed card payment (idempotent: a checkout settles once)."""
    from app.services import payment_link_service

    co = (await db.execute(select(LinkCheckout).where(LinkCheckout.reference == reference).with_for_update())
          ).scalar_one_or_none()
    if co is None:
        raise ApiError("Checkout not found", status_code=404)
    if co.status != "pending":
        return co.status
    if not paid:
        co.status, co.completed_at = "failed", datetime.now(UTC)
        return "failed"
    link = await payment_link_service.lock_link(db, co.payment_link_id)
    amount = payment_link_service.validate_link_amount(link, str(co.amount))
    await payment_link_service.settle_link_payment(
        db, link, amount, source=posting.debit(await ledger_accounts.provider_clearing(db, clearing_code(co.provider),
                                                                                        co.currency), amount),
        method="card", payer_name=co.payer_name, payer_email=co.payer_email, payer_user_id=None,
        reference=co.reference)
    co.status, co.completed_at = "completed", datetime.now(UTC)
    co.provider_reference = provider_reference
    await db.flush()
    return "completed"
