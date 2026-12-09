"""Dual wallets: every customer has a USD core wallet (it funds their Visa
card and is the primary wallet in Zimbabwe and everywhere without a local
sub-wallet), plus a local-currency sub-wallet where BukkaPay supports one:
ZAR in South Africa, BWP in Botswana.

`ensure_wallets` is idempotent: it runs at sign-up and again whenever a
customer signs in or lists their wallets, so existing customers get their
missing USD core / local wallet without a bulk data migration. Balances are
never touched here; a wallet starts at 0 and only the ledger moves money.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.models.wallet import WalletCard

CORE = "core_usd"
LOCAL = "local_sub"
CORE_CURRENCY = "USD"
# Countries with a local-currency sub-wallet. Everyone else (Zimbabwe included) is USD-only.
# Set by LOCAL_WALLET_COUNTRIES (default "ZA:ZAR,BW:BWP"); add Namibia, Zambia, Mozambique… there once the
# country's safeguarding trust account is open (docs/card-topups-and-safeguarding.md).
LOCAL_SUB_CURRENCY: dict[str, str] = {"ZA": "ZAR", "BW": "BWP"}


def local_wallet_map() -> dict[str, str]:
    from app.core.config import get_settings

    raw = (get_settings().local_wallet_countries or "").strip()
    out: dict[str, str] = {}
    for part in raw.split(","):
        cc, _, ccy = part.strip().partition(":")
        if len(cc.strip()) == 2 and len(ccy.strip()) == 3:
            out[cc.strip().upper()] = ccy.strip().upper()
    return out or dict(LOCAL_SUB_CURRENCY)


def local_currency_for(country: str | None) -> str | None:
    return local_wallet_map().get((country or "").upper())


@dataclass
class Wallets:
    core: WalletCard
    local: WalletCard | None

    @property
    def default(self) -> WalletCard:
        return self.local or self.core


def _new_wallet(user: User, currency: str, wallet_type: str, *, default: bool) -> WalletCard:
    title = "USD Card & Global Wallet" if wallet_type == CORE else f"{currency} Wallet"
    return WalletCard(user_id=user.id, title=title, balance=Decimal("0.00"), currency=currency,
                      icon="credit-card" if wallet_type == CORE else "wallet", color="blue",
                      is_default=default, wallet_type=wallet_type)


def is_complete(user: User, wallets) -> bool:
    """True when ensure_wallets would change nothing: core USD wallet, local sub-wallet (where the country has one)
    and a default wallet all exist. Lets hot read paths skip the locking setup step."""
    types = {(w.currency, w.wallet_type) for w in wallets}
    local_ccy = local_currency_for(user.residence_country)
    return ((CORE_CURRENCY, CORE) in types and (not local_ccy or (local_ccy, LOCAL) in types)
            and any(w.is_default for w in wallets))


async def ensure_wallets(db: AsyncSession, user: User, *, request_card: bool = True) -> Wallets:
    """Create (or label) the customer's USD core wallet and local sub-wallet."""
    from app.reference import currencies

    wallets = list((await db.execute(
        select(WalletCard).where(WalletCard.user_id == user.id).order_by(WalletCard.created_at, WalletCard.id)
        .with_for_update()
    )).scalars())
    has_default = any(w.is_default for w in wallets)
    local_ccy = local_currency_for(user.residence_country)
    changed: set[str] = set()

    async def primary(currency: str, wallet_type: str, make_default: bool) -> WalletCard:
        found = next((w for w in wallets if w.currency == currency and w.wallet_type == wallet_type), None)
        if found is None:
            # A wallet from before dual wallets: label the default/oldest one in that currency.
            candidates = [w for w in wallets if w.currency == currency and w.wallet_type == "extra"]
            found = next((w for w in candidates if w.is_default), None) or (candidates[0] if candidates else None)
            if found is not None:
                found.wallet_type = wallet_type
                changed.add(wallet_type)
        if found is None:
            await currencies.require_wallet_currency(db, currency)
            found = _new_wallet(user, currency, wallet_type, default=make_default)
            db.add(found)
            wallets.append(found)
            changed.add(wallet_type)
        return found

    local = await primary(local_ccy, LOCAL, not has_default) if local_ccy else None
    core = await primary(CORE_CURRENCY, CORE, not has_default and local is None)
    if not any(w.is_default for w in wallets):
        (local or core).is_default = True
    await db.flush()
    # Only when the core wallet is new to this call: listing wallets again must not queue
    # a second issuance while the first is still in the outbox.
    if request_card and CORE in changed:
        from app.cards import service as card_service

        await card_service.request_card(db, core)
    return Wallets(core=core, local=local)


async def core_wallet(db: AsyncSession, user_id) -> WalletCard | None:
    return (await db.execute(select(WalletCard).where(
        WalletCard.user_id == user_id, WalletCard.wallet_type == CORE))).scalar_one_or_none()


async def wallet_for(db: AsyncSession, user_id, currency: str, *, lock: bool = False) -> WalletCard | None:
    """The customer's primary wallet in `currency` (core USD or local sub-wallet)."""
    stmt = select(WalletCard).where(WalletCard.user_id == user_id, WalletCard.currency == currency.upper(),
                                    WalletCard.wallet_type.in_((CORE, LOCAL)))
    if lock:
        stmt = stmt.with_for_update()
    return (await db.execute(stmt)).scalar_one_or_none()
