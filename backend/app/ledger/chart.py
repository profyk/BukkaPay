"""BukkaPay's system chart of accounts: the SYS_* accounts, per currency.

A ledger account holds exactly one currency, so each SYS_* name exists once
per supported currency, e.g. SYS_REVENUE_FX_ZAR / _USD / _BWP. Every account
is in one of three segregated categories (enforced by the database):

    customer  wallet:<card_id>                 a customer's wallet
    merchant  merchant:<merchant_id>:<CCY>     a merchant's balance
    system    everything else                  BukkaPay's own books

System accounts that already existed under an older code keep that code (so
the money already in them stays traceable) and gain the SYS_* system_code.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

LAUNCH_CURRENCIES = ("ZAR", "USD", "BWP")
# Southern Africa next, as each country's trust account opens (SYS_* accounts are created on first use).
REGION_CURRENCIES = ("NAD", "ZMW", "MZN", "LSL", "SZL", "MWK", "AOA")


@dataclass(frozen=True)
class SystemAccount:
    name: str          # SYS_* name without the currency suffix
    code: str          # ledger code template, {ccy} = currency
    title: str
    type: str          # asset | liability | equity | revenue | expense
    allow_negative: bool = False
    purpose: str = ""


SYSTEM_ACCOUNTS: tuple[SystemAccount, ...] = (
    SystemAccount("SYS_SAFEGUARD", "safeguard:{ccy}", "Safeguarded funds", "asset",
                  purpose="Customer and merchant money held 1:1 at the safeguarding bank/custodian"),
    SystemAccount("SYS_FX_POOL", "fx:position:{ccy}", "FX pool", "asset", allow_negative=True,
                  purpose="Currency bought and sold when customers swap or send across borders"),
    SystemAccount("SYS_TRADE_ESCROW", "escrow:trade:{ccy}", "Trade escrow", "liability",
                  purpose="Buyer money locked against a supplier invoice until release or refund"),
    SystemAccount("SYS_REVENUE_ESCROW_FEES", "revenue:escrow_fees:{ccy}", "Trade escrow fee revenue", "revenue",
                  purpose="The 1.0–1.5% fee on released trade escrow"),
    SystemAccount("SYS_REVENUE_FX", "revenue:fx:{ccy}", "FX spread revenue", "revenue",
                  purpose="The spread BukkaPay earns on currency swaps"),
    SystemAccount("SYS_REVENUE_MERCHANT_FEES", "revenue:merchant_fees:{ccy}", "Merchant fee revenue", "revenue",
                  purpose="Fees merchants pay on QR and checkout payments"),
    SystemAccount("SYS_REVENUE_POS_CUSTOMER_FEES", "revenue:pos_customer_fees:{ccy}", "POS customer fee revenue",
                  "revenue", purpose="Customer-facing fees on POS Connect checkout payments (only where configured)"),
    SystemAccount("SYS_REVENUE_CASHOUT", "revenue:cashout:{ccy}", "Cash-out fee revenue", "revenue",
                  purpose="Flat fees on withdrawals to bank or mobile money"),
    SystemAccount("SYS_REVENUE_INTERCHANGE", "revenue:interchange:{ccy}", "Card interchange revenue", "revenue",
                  purpose="Interchange earned on virtual card spend"),
    SystemAccount("SYS_REVENUE_ACCOUNT_FEES", "revenue:account_fees:{ccy}", "Monthly account fee revenue", "revenue",
                  purpose="The monthly BukkaPay account fee"),
    SystemAccount("SYS_REVENUE_SUBSCRIPTIONS", "revenue:subscriptions:{ccy}", "Merchant plan revenue", "revenue",
                  purpose="Monthly and yearly merchant plan fees, paid from the business balance"),
    SystemAccount("SYS_REVENUE_MARKETPLACE", "revenue:marketplace:{ccy}", "Marketplace commission revenue", "revenue",
                  purpose="BukkaPay's commission on digital marketplace purchases (the rest is the merchant's)"),
    SystemAccount("SYS_REVENUE_SUBSCRIPTION_FEES", "revenue:subscription_fees:{ccy}", "Subscription fee revenue",
                  "revenue", purpose="BukkaPay's fee on customers' subscription payments to merchants"),
    SystemAccount("SYS_REVENUE_CONTRIBUTIONS", "revenue:contributions:{ccy}", "Contribution fee revenue", "revenue",
                  purpose="BukkaPay's fee on crowdfunding contributions (the rest goes to the organiser's wallet)"),
    SystemAccount("SYS_AGENT_CASHOUT_HOLD", "agent:cashout_hold:{ccy}", "Agent cash-out holds", "liability",
                  purpose="Customer money held against an issued cash-out code until an agent pays it out"),
    SystemAccount("SYS_EXPENSE_AGENT_COMMISSION", "expense:agent_commission:{ccy}", "Agent commissions", "expense",
                  purpose="Commission BukkaPay pays cash agents on cash-in"),
    SystemAccount("SYS_FLIGHT_SETTLEMENT", "payable:travel_operators:{ccy}", "Flight settlement", "liability",
                  purpose="Ticket money owed to airlines until settled with them"),
    SystemAccount("SYS_CARD_HOLD_ESCROW", "card:holds:{ccy}", "Card authorisation holds", "liability",
                  purpose="Card authorisations approved but not yet cleared"),
    # ── Treasury: where the money behind customer balances actually sits ─────
    SystemAccount("SYS_TREASURY_RAIN_USDC", "treasury:rain_usdc:{ccy}", "Rain USDC collateral", "asset",
                  purpose="USDC collateral at Rain backing USD core wallets and Visa card spend"),
    SystemAccount("SYS_TREASURY_YELLOWCARD_FLOAT", "treasury:yellowcard:{ccy}", "Yellow Card float", "asset",
                  allow_negative=True,
                  purpose="Our balance at Yellow Card: deposits collected in, payouts paid out"),
    SystemAccount("SYS_TREASURY_LOCAL_BANK", "treasury:local_bank:{ccy}", "Safeguarding trust account", "asset",
                  purpose="Customer money in the safeguarding trust account at the custodian bank (Access Bank "
                          "across Southern Africa), backing local-currency wallet balances"),
    SystemAccount("SYS_TREASURY_ZIM_MOMO", "treasury:zim_momo:{ccy}", "Zimbabwe mobile money float", "asset",
                  allow_negative=True,
                  purpose="Our EcoCash USD / InnBucks merchant balance for Zimbabwe pay-ins and pay-outs"),
    SystemAccount("SYS_PAYOUT_HOLD", "payout:holds:{ccy}", "Withdrawal holds", "liability",
                  purpose="Customer money held for a bank / mobile-money withdrawal until the rail confirms"),
    # ── Revenue ─────────────────────────────────────────────────────────────
    SystemAccount("SYS_REVENUE_CARD_FEES", "revenue:card_fees:{ccy}", "Card fee revenue", "revenue",
                  purpose="Monthly card fees and card transaction fees"),
    SystemAccount("SYS_REVENUE_WITHDRAWAL_FEES", "revenue:withdrawal_fees:{ccy}", "Withdrawal fee revenue",
                  "revenue", purpose="Flat fees on withdrawals to bank or mobile money"),
    SystemAccount("SYS_REVENUE_AGENT_FEES", "revenue:agent_fees:{ccy}", "Cash agent fees (BukkaPay share)",
                  "revenue", purpose="BukkaPay's half of cash-in / cash-out fees at agents"),
    SystemAccount("SYS_REVENUE_DEPOSIT_FEES", "revenue:deposit_fees:{ccy}", "Deposit fee revenue", "revenue",
                  purpose="Fees on deposits (0 by default: BukkaPay absorbs the rail's cost)"),
    SystemAccount("SYS_EXPENSE_CHARGEBACKS", "expense:chargebacks:{ccy}", "Card chargeback losses", "expense",
                  purpose="Card top-ups reversed by the cardholder's bank that the wallet couldn't cover"),
    SystemAccount("SYS_EXPENSE_RAIL_FEES", "expense:rail_fees:{ccy}", "Payment rail costs", "expense",
                  purpose="What the rail (Yellow Card, mobile money) charged us that the customer didn't pay"),
)

_BY_NAME = {a.name: a for a in SYSTEM_ACCOUNTS}


def system_code_for(code: str) -> str | None:
    """SYS_* code for a ledger code, e.g. 'revenue:fx:ZAR' -> 'SYS_REVENUE_FX_ZAR'."""
    for a in SYSTEM_ACCOUNTS:
        prefix = a.code.split("{ccy}")[0]
        if code.startswith(prefix) and code.count(":") == a.code.count(":"):
            ccy = code[len(prefix):]
            if len(ccy) == 3 and ccy.isalpha() and ccy.isupper():
                return f"{a.name}_{ccy}"
    return None


def category_for(code: str) -> str:
    if code.startswith("wallet:"):
        return "customer"
    if code.startswith("merchant:"):
        return "merchant"
    return "system"


async def sys_account(db: AsyncSession, name: str, currency: str):
    """The SYS_* account for a currency, created on first use."""
    from app.ledger.accounts import system_account

    a = _BY_NAME[name]
    return await system_account(db, a.code.format(ccy=currency), f"{a.title} ({currency})", a.type, currency,
                                allow_negative=a.allow_negative)
