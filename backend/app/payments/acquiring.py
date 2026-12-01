"""Card checkout for payment links (payers abroad: GBP, USD, EUR …).

A hosted checkout: the payer is sent to the acquirer's page, so card numbers
never touch BukkaPay. The acquirer confirms by a signed webhook; we then book
the payment (acquirer clearing -> FX -> the link creator's wallet).

Modes (ACQUIRER_ENV):
  sandbox  development / tests: no real card; the pay page offers "Simulate
           payment" (only on a non-production API).
  off      production default until a card-acceptance provider is contracted
           and wired in `LiveAcquirer`: the card option is hidden, and payers
           use a BukkaPay wallet or Instant EFT instead.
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
    return env if env in ("sandbox", "off") else "off"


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
    co = LinkCheckout(payment_link_id=link.id, amount=amount, currency=link.currency, provider=mode(),
                      reference="CHK-" + secrets.token_hex(6).upper(), status="pending",
                      payer_name=(payer_name or "")[:120] or None, payer_email=(payer_email or "")[:200] or None)
    db.add(co)
    await db.flush()
    return co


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
        db, link, amount, source=posting.debit(await ledger_accounts.provider_clearing(db, f"acquirer_{co.provider}",
                                                                                        co.currency), amount),
        method="card", payer_name=co.payer_name, payer_email=co.payer_email, payer_user_id=None,
        reference=co.reference)
    co.status, co.completed_at = "completed", datetime.now(UTC)
    co.provider_reference = provider_reference
    await db.flush()
    return "completed"
