"""Wallet top-ups and bank / mobile-money withdrawals through Yellow Card.

Each country uses its own rail (app.network.banking): Yellow Card serves South
Africa (ZAR, bank / instant EFT) and Botswana (BWP, bank and mobile money).
Yellow Card settles with BukkaPay in USD(C), so every movement has a USD leg
on SYS_TREASURY_YELLOWCARD_FLOAT_USD and the local leg goes through the FX
pool; every journal balances per currency.

Top-up (RECEIVE.COMPLETE), auto-convert on (default):
    Dr Yellow Card float (USD)  usd            Cr IB wallet (USD)       usd − spread − fee
                                               Cr FX revenue (USD)      spread
                                               Cr deposit fees (USD)    fee
Top-up, stay local:
    Dr Yellow Card float (USD)  usd            Cr FX pool (USD)         usd
    Dr FX pool (local)          local          Cr LB wallet (local)     local − fee
                                               Cr deposit fees (local)  fee
Withdrawal submitted (hold):
    Dr wallet (W)               amount + fee   Cr withdrawal holds (W)  amount + fee
Withdrawal paid (SEND.COMPLETE):
    Dr withdrawal holds (W)     amount + fee   Cr withdrawal fees (W)   fee
                                               Cr FX pool (W)           amount
    Dr FX pool (USD)            usd cost       Cr Yellow Card float (USD) usd cost
Withdrawal failed: the hold goes back to the wallet.

`amount` (what leaves the wallet, excluding the fee) buys the local payout at
our customer rate (Yellow Card rate less the configured spread) when the
wallet isn't already in the payout currency.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import ApiError
from app.integrations import yellowcard as yc
from app.ledger import accounts as ledger_accounts
from app.ledger import chart, posting
from app.models.enums import TransactionType
from app.models.ledger import FundingRequest, WithdrawalRequest
from app.models.user import User
from app.models.wallet import Transaction, WalletCard
from app.network import banking, fees, limits
from app.wallets import provisioning


async def _notify(db: AsyncSession, user_id, ok: bool, title: str, message: str, ref: str) -> None:
    """In-app + push (money category: customers can switch it off in Notification settings)."""
    from app.models.enums import NotificationType
    from app.services import notification_service

    await notification_service.create_notification(
        db, user_id, NotificationType.SUCCESS if ok else NotificationType.ERROR, title, message,
        related_id=ref, related_type="transfer")

PROVIDER = "yellowcard"
CENT = Decimal("0.01")
# Country → payout / deposit currency on Yellow Card: the customer's local wallet currency
# (LOCAL_WALLET_COUNTRIES). Whether Yellow Card is usable there is decided by its country coverage
# (Admin → Network → Providers), so new Southern African countries switch on without code changes.
LOCAL = {"ZA": "ZAR", "BW": "BWP"}
CHANNELS = {"ZA": ("bank",), "BW": ("bank", "momo")}
DEFAULT_CHANNELS = ("bank", "momo")  # elsewhere in the region mobile money is the main rail


def _channels(country: str) -> tuple[str, ...]:
    return CHANNELS.get(country, DEFAULT_CHANNELS)


def _q(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def _local_currency(user: User) -> tuple[str, str]:
    from app.wallets import provisioning

    country = (user.residence_country or "").upper()
    ccy = provisioning.local_currency_for(country)
    if not ccy:
        raise ApiError("Bank top-ups and withdrawals aren't available in your country yet", status_code=403)
    return country, ccy


async def _spread_pct(db: AsyncSession, product: str, country: str, currency: str) -> Decimal:
    """Admin-configured conversion spread (fee schedule `product`, percentage only)."""
    rule = await fees.compute(db, product, Decimal("100"), currency=currency, country=country)
    return rule.fee  # % of 100


async def _user(db: AsyncSession, user_id) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise ApiError("User not found", status_code=404)
    if user.frozen:
        raise ApiError("Your account is restricted", status_code=403)
    return user


# ─── top-ups ────────────────────────────────────────────────────────────────


async def start_topup(db: AsyncSession, user_id, *, amount: str, channel: str = "bank",
                      momo_number: str | None = None, network_id: str | None = None) -> dict:
    user = await _user(db, user_id)
    country, local = _local_currency(user)
    if channel not in _channels(country):
        raise ApiError(f"{channel} top-ups aren't available in your country")
    capability = "collect_mobile_money" if channel == "momo" else "collect_bank"
    await banking.require_live(db, provider=PROVIDER, country=country, capability=capability, currency=local)
    local_amount = posting.parse_amount(amount)
    if local_amount < Decimal("10"):
        raise ApiError(f"The minimum top-up is {local} 10.00")
    wallets = await provisioning.ensure_wallets(db, user, request_card=False)
    convert = get_settings().yellowcard_deposit_auto_convert
    target = wallets.core if (convert or wallets.local is None) else wallets.local
    await limits.check(db, user, "funding", local_amount, currency=local, country=country)

    reference = "TOP-" + secrets.token_hex(6).upper()
    source: dict = {"accountType": channel}
    if channel == "momo":
        if not (momo_number and network_id):
            raise ApiError("Enter your mobile money number and network")
        source |= {"accountNumber": momo_number, "networkId": network_id}
    try:
        client = yc.Client()
        result = await client.submit_collection(
            sequence_id=reference, country=country, currency=local, local_amount=local_amount, channel_type=channel,
            channel_id=None, customer_uid=str(user.id), source=source,
            redirect_url=get_settings().yellowcard_redirect_url if country == "ZA" else None)
    except yc.YellowCardUnavailable as e:
        # Failover: point the customer at the other live top-up options in their country (card, Stitch, Paynow).
        raise await banking.unavailable(db, country=country, failed_provider=PROVIDER, bucket="topUp",
                                        message=f"Yellow Card is unavailable right now ({e}).") from e
    except yc.YellowCardError as e:
        raise ApiError(f"Yellow Card couldn't start the top-up: {e}", status_code=502) from e

    funding = FundingRequest(
        purpose="wallet_topup", user_id=user.id, wallet_card_id=target.id, provider=PROVIDER,
        provider_reference=str(result["id"]), reference=reference, amount=local_amount, currency=local,
        status="pending", channel=channel, credit_currency=target.currency,
    )
    db.add(funding)
    await db.flush()
    return {"reference": reference, "providerReference": funding.provider_reference, "status": "pending",
            "amount": str(local_amount), "currency": local, "creditCurrency": target.currency,
            "redirectUrl": result.get("redirectUrl"), "bankInfo": result.get("bankInfo"),
            "channel": channel}


async def complete_topup(db: AsyncSession, funding: FundingRequest, *, usd: Decimal, local_amount: Decimal) -> None:
    if funding.status != "pending":
        return
    if abs(_q(local_amount) - funding.amount) > CENT:
        funding.status, funding.review_reason = "review", (
            f"Yellow Card collected {local_amount} {funding.currency}, expected {funding.amount}")
        return
    user = await db.get(User, funding.user_id)
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == funding.wallet_card_id)
                               .with_for_update())).scalar_one()
    country = (user.residence_country or "").upper()
    usd = _q(usd)
    yc_float = await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", "USD")
    if wallet.currency == "USD":
        spread = _q(usd * await _spread_pct(db, "fx_deposit_conversion", country, "USD") / 100)
        fee = (await fees.compute(db, "deposit", usd, currency="USD", country=country)).fee
        credit = usd - spread - fee
        if credit <= 0:
            raise ApiError("Top-up too small to cover fees", status_code=409)
        legs = [posting.debit(yc_float, usd), posting.credit(await ledger_accounts.wallet_account(db, wallet), credit)]
        if spread > 0:
            legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_FX", "USD"), spread))
        if fee > 0:
            legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_DEPOSIT_FEES", "USD"), fee))
        details = {"usd": str(usd), "local": str(local_amount), "spread": str(spread), "fee": str(fee)}
    else:
        fee = (await fees.compute(db, "deposit", funding.amount, currency=wallet.currency, country=country)).fee
        credit = funding.amount - fee
        legs = [posting.debit(yc_float, usd),
                posting.credit(await chart.sys_account(db, "SYS_FX_POOL", "USD"), usd),
                posting.debit(await chart.sys_account(db, "SYS_FX_POOL", wallet.currency), funding.amount),
                posting.credit(await ledger_accounts.wallet_account(db, wallet), credit)]
        if fee > 0:
            legs.append(posting.credit(await chart.sys_account(db, "SYS_REVENUE_DEPOSIT_FEES", wallet.currency), fee))
        details = {"usd": str(usd), "local": str(funding.amount), "fee": str(fee)}
    entry = await posting.post(db, kind="yellowcard_topup", description=f"Top-up {funding.reference}",
                               legs=legs, details={"reference": funding.reference, **details})
    funding.status, funding.completed_at = "completed", datetime.now(UTC)
    funding.journal_entry_id, funding.provider_amount, funding.credit_amount = entry.id, usd, credit
    db.add(Transaction(user_id=user.id, card_id=wallet.id, title=f"Top-up ({funding.currency} {funding.amount})",
                       category="topup", amount=credit, type=TransactionType.CREDIT, icon="arrow-down-circle"))
    await _notify(db, user.id, True, "Money added",
                  f"{wallet.currency} {credit} is in your {'USD' if wallet.currency == 'USD' else wallet.currency} "
                  f"wallet (top-up of {funding.currency} {funding.amount}).", funding.reference)


async def fail_topup(db: AsyncSession, funding: FundingRequest, reason: str | None) -> None:
    if funding.status == "pending":
        funding.status, funding.review_reason = "failed", (reason or "Yellow Card reported the payment failed")[:200]
        await _notify(db, funding.user_id, False, "Top-up didn't go through",
                      f"Your {funding.currency} {funding.amount} top-up failed. No money was taken by BukkaPay.",
                      funding.reference)


# ─── withdrawals ────────────────────────────────────────────────────────────


async def quote_withdrawal(db: AsyncSession, user: User, wallet: WalletCard, payout_amount: Decimal) -> dict:
    country, local = _local_currency(user)
    fee = (await fees.compute(db, "withdrawal", payout_amount, currency=wallet.currency, country=country)).fee
    if wallet.currency == local:
        return {"debit": payout_amount, "fee": fee, "rate": None}
    if wallet.currency != "USD":
        raise ApiError(f"Withdraw from your {local} or USD wallet")
    rate = await yc.Client().rate(local)  # local per USD when Yellow Card sells USD for local
    spread = await _spread_pct(db, "fx_withdrawal_conversion", country, "USD")
    customer_rate = rate.sell * (1 - spread / 100)
    debit = (payout_amount / customer_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    return {"debit": debit, "fee": fee, "rate": str(customer_rate.quantize(Decimal("0.0001"), rounding=ROUND_DOWN))}


async def start_withdrawal(db: AsyncSession, user_id, *, wallet_id: str, amount: str, channel: str,
                           account_number: str, account_name: str, network_id: str, bank_name: str | None = None
                           ) -> WithdrawalRequest:
    from app.services import pin_service  # noqa: F401  (PIN is checked by the route)

    user = await _user(db, user_id)
    country, local = _local_currency(user)
    if channel not in _channels(country):
        raise ApiError(f"{channel} withdrawals aren't available in your country")
    capability = "payout_mobile_money" if channel == "momo" else "payout_bank"
    await banking.require_live(db, provider=PROVIDER, country=country, capability=capability, currency=local)
    payout_amount = posting.parse_amount(amount)
    if payout_amount < Decimal("50"):
        raise ApiError(f"The minimum withdrawal is {local} 50.00")
    if not (account_number and account_name and network_id):
        raise ApiError("Enter the account number, account holder and bank or network")
    try:
        wid = uuid.UUID(str(wallet_id))
    except ValueError as e:
        raise ApiError("Wallet not found", status_code=404) from e
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == wid, WalletCard.user_id == user.id)
                               .with_for_update())).scalar_one_or_none()
    if wallet is None:
        raise ApiError("Wallet not found", status_code=404)
    if wallet.frozen or wallet.blocked or wallet.flagged:
        raise ApiError("This wallet is restricted", status_code=403)
    try:
        q = await quote_withdrawal(db, user, wallet, payout_amount)
    except yc.YellowCardUnavailable as e:
        raise await banking.unavailable(db, country=country, failed_provider=PROVIDER, bucket="withdraw",
                                        message=f"Yellow Card withdrawals are unavailable right now ({e}).") from e
    total = q["debit"] + q["fee"]
    if wallet.balance < total:
        raise ApiError(f"Insufficient balance: you need {wallet.currency} {total}", status_code=409)
    from app.ledger import funds

    await funds.require(db, wallet, total, what="withdraw", outbound=True)  # card top-ups still on hold stay
    await limits.check(db, user, "withdrawal", q["debit"], currency=wallet.currency, country=country)

    reference = "WDL-" + secrets.token_hex(6).upper()
    hold = await posting.post(
        db, kind="yellowcard_withdrawal_hold", description=f"Withdrawal {reference}",
        legs=[posting.debit(await ledger_accounts.wallet_account(db, wallet), total),
              posting.credit(await chart.sys_account(db, "SYS_PAYOUT_HOLD", wallet.currency), total)],
        details={"reference": reference, "payout": f"{local} {payout_amount}", "fee": str(q["fee"]),
                 "rate": q["rate"]})
    request = WithdrawalRequest(
        user_id=user.id, wallet_card_id=wallet.id, provider=PROVIDER, reference=reference, amount=q["debit"],
        currency=wallet.currency, bank_id=network_id[:60], account_number_last4=account_number[-4:],
        account_name=account_name[:200], status="submitted", debit_entry_id=hold.id, channel=channel,
        payout_currency=local, payout_amount=payout_amount, fee=q["fee"])
    db.add(request)
    await db.flush()
    destination = {"accountType": channel, "accountNumber": account_number, "accountName": account_name,
                   "networkId": network_id}
    if bank_name:
        destination["accountBank"] = bank_name
    try:
        result = await yc.Client().submit_payment(
            sequence_id=reference, country=country, currency=local, local_amount=payout_amount, channel_type=channel,
            channel_id=None, destination=destination,
            sender={"name": user.kyc_full_name or user.name, "country": country, "phone": user.phone or "",
                    "email": user.email}, reason="other")
    except yc.YellowCardUncertain as e:
        # Yellow Card may have accepted it: the money stays held and the withdrawal stays "submitted" until its
        # signed webhook (matched by our reference) completes or fails it. Never refund on an unknown outcome.
        request.failure_reason = f"Awaiting Yellow Card's confirmation: {e}"[:500]
        await _notify(db, user.id, True, "Withdrawal processing",
                      f"We're waiting for confirmation of your {local} {payout_amount} withdrawal. "
                      "If it doesn't go through, the money comes back to your wallet automatically.", reference)
        await db.flush()
        return request
    except (yc.YellowCardError, yc.YellowCardUnavailable) as e:
        await _release(db, request, f"Yellow Card refused the withdrawal: {e}")
        return request
    request.provider_reference = str(result["id"])
    db.add(Transaction(user_id=user.id, card_id=wallet.id, title=f"Withdrawal to {account_name}",
                       category="withdrawal", amount=total, type=TransactionType.DEBIT, icon="arrow-up-circle"))
    await _notify(db, user.id, True, "Withdrawal on its way",
                  f"{local} {payout_amount} to {account_name} (••{account_number[-4:]}). We'll tell you when it lands.",
                  reference)
    await db.flush()
    return request


async def complete_withdrawal(db: AsyncSession, request: WithdrawalRequest, *, usd_cost: Decimal) -> None:
    if request.status != "submitted":
        return
    w = request.currency
    usd_cost = _q(usd_cost)
    legs = [posting.debit(await chart.sys_account(db, "SYS_PAYOUT_HOLD", w), request.amount + request.fee),
            posting.credit(await chart.sys_account(db, "SYS_FX_POOL", w), request.amount),
            posting.debit(await chart.sys_account(db, "SYS_FX_POOL", "USD"), usd_cost),
            posting.credit(await chart.sys_account(db, "SYS_TREASURY_YELLOWCARD_FLOAT", "USD"), usd_cost)]
    if request.fee > 0:
        legs.insert(1, posting.credit(await chart.sys_account(db, "SYS_REVENUE_WITHDRAWAL_FEES", w), request.fee))
    await posting.post(db, kind="yellowcard_withdrawal_paid", description=f"Withdrawal {request.reference} paid",
                       legs=legs, details={"reference": request.reference, "usd_cost": str(usd_cost)})
    request.status = "completed"
    await _notify(db, request.user_id, True, "Withdrawal paid",
                  f"{request.payout_currency} {request.payout_amount} was paid to {request.account_name} "
                  f"(••{request.account_number_last4}).", request.reference)


async def _release(db: AsyncSession, request: WithdrawalRequest, reason: str) -> None:
    wallet = (await db.execute(select(WalletCard).where(WalletCard.id == request.wallet_card_id)
                               .with_for_update())).scalar_one()
    total = request.amount + request.fee
    entry = await posting.post(
        db, kind="yellowcard_withdrawal_reversed", description=f"Withdrawal {request.reference} returned",
        legs=[posting.debit(await chart.sys_account(db, "SYS_PAYOUT_HOLD", request.currency), total),
              posting.credit(await ledger_accounts.wallet_account(db, wallet), total)],
        details={"reference": request.reference, "reason": reason[:200]})
    request.status, request.failure_reason, request.reversal_entry_id = "failed", reason[:500], entry.id
    db.add(Transaction(user_id=request.user_id, card_id=wallet.id, title="Withdrawal returned",
                       category="withdrawal", amount=total, type=TransactionType.CREDIT, icon="arrow-down-circle"))
    await _notify(db, request.user_id, False, "Withdrawal returned",
                  f"Your withdrawal couldn't be paid, so {request.currency} {total} is back in your wallet.",
                  request.reference)


async def fail_withdrawal(db: AsyncSession, request: WithdrawalRequest, reason: str | None) -> None:
    if request.status == "submitted":
        await _release(db, request, reason or "Yellow Card reported the payout failed")


# ─── webhooks ───────────────────────────────────────────────────────────────


async def apply_webhook(db: AsyncSession, payload: dict) -> str:
    """RECEIVE.* → top-up, SEND.* → withdrawal (or a send-abroad payout). Returns what happened."""
    event = str(payload.get("event") or "")
    kind = event.split(".")[0].upper()
    status = yc.status_of(payload.get("status") or event)
    provider_id, sequence_id = str(payload.get("id") or ""), str(payload.get("sequenceId") or "")
    if kind in ("RECEIVE", "COLLECTION"):
        funding = (await db.execute(select(FundingRequest).where(
            FundingRequest.provider == PROVIDER,
            (FundingRequest.provider_reference == provider_id) | (FundingRequest.reference == sequence_id))
            .with_for_update())).scalar_one_or_none()
        if funding is None:
            from app.payments import merchant_payouts

            handled = await merchant_payouts.apply_topup_event(db, sequence_id, status)
            return handled if handled is not None else "unknown_collection"
        if status == "complete":
            usd, local = await _amounts(payload, "collection", provider_id)
            await complete_topup(db, funding, usd=usd, local_amount=local if local is not None else funding.amount)
            return "topup_completed"
        if status == "failed":
            await fail_topup(db, funding, payload.get("errorCode"))
            return "topup_failed"
        return "pending"
    if kind in ("SEND", "PAYMENT"):
        request = (await db.execute(select(WithdrawalRequest).where(
            WithdrawalRequest.provider == PROVIDER,
            (WithdrawalRequest.provider_reference == provider_id) | (WithdrawalRequest.reference == sequence_id))
            .with_for_update())).scalar_one_or_none()
        if request is None:
            from app.payments import merchant_payouts

            usd = (await _amounts(payload, "payment", provider_id))[0] if status == "complete" else None
            handled = await merchant_payouts.apply_event(db, sequence_id, status, usd)
            if handled is not None:
                return handled
            return await _apply_payout_event(db, payload, status, provider_id)
        if status == "complete":
            usd, _ = await _amounts(payload, "payment", provider_id)
            await complete_withdrawal(db, request, usd_cost=usd)
            return "withdrawal_completed"
        if status == "failed":
            await fail_withdrawal(db, request, payload.get("errorCode"))
            return "withdrawal_failed"
        return "pending"
    return "ignored"


async def _amounts(payload: dict, kind: str, provider_id: str) -> tuple[Decimal, Decimal | None]:
    """USD and local amounts: from the webhook if present, else from Yellow Card's API."""
    if payload.get("amount") is not None:
        local = payload.get("localAmount")
        return Decimal(str(payload["amount"])), Decimal(str(local)) if local is not None else None
    client = yc.Client()
    data = await (client.get_collection(provider_id) if kind == "collection" else client.get_payment(provider_id))
    local = data.get("localAmount")
    return Decimal(str(data["amount"])), Decimal(str(local)) if local is not None else None


async def _apply_payout_event(db: AsyncSession, payload: dict, status: str, provider_id: str) -> str:
    """Send-abroad payouts made through the Yellow Card payout rail."""
    from app.payouts import rails as rails_mod
    from app.payouts import service as payout_service

    mapped = {"complete": "paid", "failed": "failed"}.get(status)
    if mapped is None:
        return "pending"
    event = rails_mod.StatusEvent(event_id=f"{provider_id}:{payload.get('event')}", provider_reference=provider_id,
                                  status=mapped, reason=payload.get("errorCode"))
    return await payout_service.apply_event(db, PROVIDER, event)
