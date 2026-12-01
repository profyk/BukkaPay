"""Yellow Card top-ups, bank / mobile-money withdrawals and webhooks.

    GET  /api/wallet/yellowcard/options        channels + banks/networks for the customer's country
    POST /api/wallet/topup/yellowcard          start a top-up (returns hosted EFT link / bank details)
    GET  /api/wallet/topup/yellowcard/{ref}    top-up status
    POST /api/wallet/withdraw/yellowcard/quote what a withdrawal costs (fee, rate, wallet debit)
    POST /api/wallet/withdraw/yellowcard       withdraw (PIN), money held until Yellow Card confirms
    POST /webhooks/yellowcard                  signed events, processed exactly once
    POST /api/dev/yellowcard/simulate          (not in production) complete/fail a mock collection or payment
"""

from __future__ import annotations

import json
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.integrations import yellowcard as yc
from app.models.ledger import FundingRequest, WithdrawalRequest
from app.models.platform import ProviderWebhook
from app.models.user import User
from app.models.wallet import WalletCard
from app.payments import yellowcard_service as svc
from app.schemas.base import CamelModel
from app.services import pin_service

router = APIRouter(tags=["yellowcard"])


class TopupIn(CamelModel):
    amount: str
    channel: str = "bank"
    momo_number: str | None = None
    network_id: str | None = None


class WithdrawQuoteIn(CamelModel):
    wallet_id: str
    amount: str


class WithdrawIn(WithdrawQuoteIn):
    channel: str = "bank"
    account_number: str = Field(min_length=4, max_length=34)
    account_name: str = Field(min_length=2, max_length=120)
    network_id: str
    bank_name: str | None = None
    pin: str | None = None


@router.get("/api/wallet/yellowcard/options")
async def options(user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    country = (user.residence_country or "").upper() if user else ""
    if country not in svc.LOCAL:
        return {"available": False, "country": country, "channels": [], "networks": []}
    try:
        client = yc.Client()
        channels, networks = await client.channels(country), await client.networks(country)
    except yc.YellowCardUnavailable as e:
        return {"available": False, "country": country, "reason": str(e), "channels": [], "networks": []}
    except yc.YellowCardError as e:
        raise ApiError(f"Yellow Card is unavailable: {e}", status_code=502) from e
    return {"available": True, "country": country, "currency": svc.LOCAL[country],
            "channels": [c for c in channels if c.get("status") == "active"],
            "networks": [{"id": n["id"], "name": n["name"], "channelType": n.get("channelType", "bank")}
                         for n in networks if n.get("status", "active") == "active"]}


@router.post("/api/wallet/topup/yellowcard", dependencies=[Depends(rate_limit("yc-topup", 20, 3600))])
async def topup(body: TopupIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    return await svc.start_topup(db, user_id, amount=body.amount, channel=body.channel,
                                 momo_number=body.momo_number, network_id=body.network_id)


@router.get("/api/wallet/topup/yellowcard/{reference}")
async def topup_status(reference: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    f = (await db.execute(select(FundingRequest).where(
        FundingRequest.reference == reference, FundingRequest.user_id == user_id,
        FundingRequest.provider == svc.PROVIDER))).scalar_one_or_none()
    if f is None:
        raise ApiError("Top-up not found", status_code=404)
    return {"reference": f.reference, "status": f.status, "amount": str(f.amount), "currency": f.currency,
            "creditCurrency": f.credit_currency, "credited": str(f.credit_amount) if f.credit_amount else None}


@router.post("/api/wallet/withdraw/yellowcard/quote")
async def withdraw_quote(body: WithdrawQuoteIn, user_id=Depends(get_current_user_id),
                         db: AsyncSession = Depends(get_db)) -> dict:
    user = await db.get(User, user_id)
    wallet = await _own_wallet(db, user_id, body.wallet_id)
    try:
        q = await svc.quote_withdrawal(db, user, wallet, Decimal(body.amount))
    except yc.YellowCardUnavailable as e:
        raise ApiError(str(e), status_code=503) from e
    country, local = svc._local_currency(user)
    return {"payoutAmount": body.amount, "payoutCurrency": local, "debit": str(q["debit"]), "fee": str(q["fee"]),
            "total": str(q["debit"] + q["fee"]), "walletCurrency": wallet.currency, "rate": q["rate"]}


@router.post("/api/wallet/withdraw/yellowcard", dependencies=[Depends(rate_limit("yc-withdraw", 10, 3600))])
async def withdraw(body: WithdrawIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    await pin_service.verify_pin(db, user_id, body.pin)
    r = await svc.start_withdrawal(db, user_id, wallet_id=body.wallet_id, amount=body.amount, channel=body.channel,
                                   account_number=body.account_number, account_name=body.account_name,
                                   network_id=body.network_id, bank_name=body.bank_name)
    if r.status == "failed":
        raise ApiError(r.failure_reason or "The withdrawal was refused; your money is back in your wallet",
                       status_code=502)
    return {"reference": r.reference, "status": r.status, "payoutAmount": str(r.payout_amount),
            "payoutCurrency": r.payout_currency, "debited": str(r.amount + r.fee), "fee": str(r.fee),
            "walletCurrency": r.currency}


@router.post("/webhooks/yellowcard")
@router.post("/api/webhooks/yellowcard", include_in_schema=False)  # also /api/v1/webhooks/yellowcard
async def webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    body = await request.body()
    if not yc.verify_webhook(body, request.headers):
        raise ApiError("Invalid signature", status_code=401)
    try:
        payload = json.loads(body)
    except ValueError as e:
        raise ApiError("Malformed event", status_code=400) from e
    return await process_event(db, payload)


async def process_event(db: AsyncSession, payload: dict) -> dict:
    """Record the event once (provider_webhooks) and apply it; duplicates are acknowledged, not re-applied."""
    from datetime import UTC, datetime

    try:
        event_id = f"{payload['id']}:{payload.get('event') or payload.get('status')}"
    except (KeyError, TypeError) as e:
        raise ApiError("Malformed event", status_code=400) from e
    inserted = (await db.execute(
        insert(ProviderWebhook)
        .values(provider=svc.PROVIDER, event_id=event_id[:200], event_type=str(payload.get("event") or "")[:80],
                signature_valid=True, payload=payload, status="received", attempts=1)
        .on_conflict_do_nothing(constraint="uq_provider_webhooks_event")
        .returning(ProviderWebhook.id))).scalar_one_or_none()
    if inserted is None:
        return {"status": "duplicate"}
    record = await db.get(ProviderWebhook, inserted)
    try:
        async with db.begin_nested():
            outcome = await svc.apply_webhook(db, payload)
        record.status = "ignored" if outcome in ("ignored", "pending", "unknown_collection") else "processed"
        record.error = outcome if record.status == "ignored" else None
    except (ApiError, yc.YellowCardError) as e:
        record.status, record.error = "failed", (getattr(e, "message", None) or str(e))[:500]
    record.processed_at = datetime.now(UTC)
    await db.flush()
    return {"status": record.status, "outcome": record.error or "ok"}


class SimulateIn(CamelModel):
    reference: str
    status: str = "complete"  # complete | failed


@router.post("/api/dev/yellowcard/simulate")
async def simulate(body: SimulateIn, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)) -> dict:
    """Mock mode only: Yellow Card 'finishes' your own top-up or withdrawal via a signed webhook."""
    if get_settings().is_production or yc.mode() != "mock":
        raise ApiError("Not available", status_code=404)
    f = (await db.execute(select(FundingRequest).where(FundingRequest.reference == body.reference,
                                                       FundingRequest.user_id == user_id))).scalar_one_or_none()
    if f is not None:
        rate = await yc.Client().rate(f.currency)
        payload = yc.webhook_payload(provider_id=f.provider_reference, sequence_id=f.reference, kind="RECEIVE",
                                     status=body.status, amount_usd=(f.amount / rate.buy).quantize(Decimal("0.01")),
                                     local_amount=f.amount)
    elif body.reference.startswith("MTU-"):  # a business balance deposit by this user's business
        from app.models.merchant import Merchant, MerchantTransaction

        m = (await db.execute(select(MerchantTransaction).join(Merchant, Merchant.id == MerchantTransaction.merchant_id)
                              .where(MerchantTransaction.reference == body.reference, Merchant.user_id == user_id))
             ).scalar_one_or_none()
        if m is None:
            raise ApiError("Not found", status_code=404)
        rate = await yc.Client().rate((await db.get(Merchant, m.merchant_id)).settlement_currency)
        payload = yc.webhook_payload(provider_id="yc-rcv-" + body.reference, sequence_id=body.reference,
                                     kind="RECEIVE", status=body.status,
                                     amount_usd=(m.amount / rate.buy).quantize(Decimal("0.01")), local_amount=m.amount)
    else:
        w = (await db.execute(select(WithdrawalRequest).where(WithdrawalRequest.reference == body.reference,
                                                              WithdrawalRequest.user_id == user_id))
             ).scalar_one_or_none()
        if w is None or not w.provider_reference:
            raise ApiError("Not found", status_code=404)
        rate = await yc.Client().rate(w.payout_currency or w.currency)
        payload = yc.webhook_payload(provider_id=w.provider_reference, sequence_id=w.reference, kind="SEND",
                                     status=body.status,
                                     amount_usd=(Decimal(w.payout_amount or w.amount) / rate.sell).quantize(Decimal("0.01")),
                                     local_amount=w.payout_amount)
    return await process_event(db, payload)


async def _own_wallet(db: AsyncSession, user_id, wallet_id: str) -> WalletCard:
    import uuid

    try:
        wid = uuid.UUID(str(wallet_id))
    except ValueError as e:
        raise ApiError("Wallet not found", status_code=404) from e
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == wid, WalletCard.user_id == user_id))
              ).scalar_one_or_none()
    if wallet is None:
        raise ApiError("Wallet not found", status_code=404)
    return wallet
