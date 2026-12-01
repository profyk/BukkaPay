"""Website content model: sections, their schemas and honest defaults.

Admins edit each section in the admin app. The website reads the merged
result from GET /api/v1/public/site and falls back to these defaults if the
API is unreachable. Defaults make no claim the platform can't back up
(no licences, uptime, country counts or settlement times that aren't true).
"""

from typing import Literal

from pydantic import Field, HttpUrl, field_validator

from app.schemas.base import CamelModel


class Link(CamelModel):
    label: str = Field(min_length=1, max_length=40)
    href: str = Field(min_length=1, max_length=300)


class Announcement(CamelModel):
    enabled: bool = False
    text: str = Field(default="", max_length=200)
    link: Link | None = None
    tone: Literal["info", "success", "warning"] = "info"


class Settings(CamelModel):
    # Kept for saved content; the website no longer has a waitlist (2026-11-29).
    launch_mode: Literal["waitlist", "live"] = "live"
    announcement: Announcement = Announcement()
    ios_url: HttpUrl | None = None
    android_url: HttpUrl | None = None
    support_email: str = Field(default="hello@bukkapay.com", max_length=120)
    sales_email: str = Field(default="hello@bukkapay.com", max_length=120)
    press_email: str = Field(default="marketing@bukkapay.com", max_length=120)
    socials: list[Link] = Field(default_factory=list, max_length=8)
    seo_title: str = Field(default="BukkaPay — Africa’s money, without borders", max_length=70)
    seo_description: str = Field(
        default="Pay, get paid and trade across borders in ZAR, BWP and USD: free wallet transfers, scan-to-pay, "
                "supplier payments and flights.",
        max_length=160,
    )

    @field_validator("support_email", "sales_email", "press_email")
    @classmethod
    def _email(cls, v: str) -> str:
        if "@" not in v:
            raise ValueError("must be an email address")
        return v.strip().lower()


class Feature(CamelModel):
    tag: str = Field(default="", max_length=20)
    title: str = Field(min_length=1, max_length=60)
    body: str = Field(min_length=1, max_length=240)


class UseCase(CamelModel):
    audience: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=80)
    body: str = Field(min_length=1, max_length=260)


class Home(CamelModel):
    eyebrow: str = Field(default="Cash-free Africa · ZAR · BWP · USD", max_length=60)
    title: str = Field(default="Africa’s money, without borders.", max_length=80)
    subtitle: str = Field(
        default="Send money to anyone in seconds, pay any shop with a scan, and pay suppliers across borders — "
                "with every rate and fee shown before you confirm. One wallet for everyday life and cross-border trade.",
        max_length=280,
    )
    benefits: list[str] = Field(default_factory=lambda: [
        "Free transfers between BukkaPay wallets",
        "Scan to pay at spaza shops, taxis and market stalls — no card machine",
        "ZAR, BWP and USD side by side — never mixed",
        "Pay suppliers across borders instantly or with Protected Escrow",
    ], max_length=5)
    features: list[Feature] = Field(default_factory=lambda: [
        Feature(tag="Everyday", title="Zero-fee transfers", body="Pay friends and family by @username, phone number or QR. Money moves between BukkaPay wallets instantly — and free."),
        Feature(tag="Everyday", title="Scan to pay", body="One scan at the counter, the taxi rank or the market stall. The merchant is paid instantly into their BukkaPay balance."),
        Feature(tag="Wallet", title="Two wallets: local and international", body="Your LB wallet holds rand or pula for everyday local payments; your IB wallet holds US dollars for your Visa card and global spending. Move between them in seconds at the live rate, with the fee shown first."),
        Feature(tag="AfCFTA trade", title="Pay suppliers across borders", body="Pay a wholesaler in Gaborone from Johannesburg instantly, or use Protected Escrow: the money is held until you confirm your goods arrived."),
        Feature(tag="Everyday", title="Cash in, cash out at local shops", body="Turn cash into wallet money, or wallet money into cash, at verified BukkaPay agents near you. Cash-out uses a one-time code, so only you can collect."),
        Feature(tag="AfCFTA trade", title="PDF trade receipts for the border", body="Download a tamper-evident PDF receipt for every supplier payment, naming buyer, seller, goods, HS codes and the rate, for smooth border clearance."),
        Feature(tag="Travel", title="Book flights in seconds", body="Search domestic and pan-African flights across airlines and pay from your ZAR, BWP or USD wallet balance with your PIN. Your booking reference arrives instantly."),
        Feature(tag="Cards · soon", title="One Visa card, smart about which wallet pays", body="Shop online worldwide once cards launch in your country. Local shops are paid from your local wallet with no FX fee, everything else from USD. Show or hide card details, block online payments or freeze it in a tap."),
        Feature(tag="Business", title="Payment links & invoices", body="Share a link or an itemised invoice on WhatsApp and watch it marked paid the moment the money arrives."),
        Feature(tag="Community", title="Stokvels & contributions", body="Pool money for a family event or a stokvel — with a clear, shared record of who paid."),
    ], max_length=12)
    use_cases: list[UseCase] = Field(default_factory=lambda: [
        UseCase(audience="Spaza shops & vendors", title="Your phone is the till", body="Show your QR code and get paid on the spot, at a low merchant fee. Start with just your ID — no business registration needed."),
        UseCase(audience="Cross-border traders", title="Buy stock without carrying cash", body="Pay suppliers across the border from your wallet, keep the receipt for the border post, and leave the cash risk behind."),
        UseCase(audience="Wholesalers", title="Invoice buyers in their currency", body="Send itemised invoices to buyers in neighbouring countries and get settled in your own currency."),
        UseCase(audience="Taxi owners & drivers", title="Fares without the cash box", body="Passengers scan and pay; you see every fare as it lands, and cash never has to change hands."),
        UseCase(audience="Families", title="Send home in seconds", body="Support family across town or across the border — free between BukkaPay wallets, with the rate shown upfront."),
    ], max_length=8)


class Plan(CamelModel):
    name: str = Field(min_length=1, max_length=30)
    price: str = Field(min_length=1, max_length=20)
    period: str = Field(default="", max_length=20)
    description: str = Field(default="", max_length=140)
    features: list[str] = Field(default_factory=list, max_length=10)
    cta: Link | None = None
    highlighted: bool = False


class Pricing(CamelModel):
    # Off until the business confirms prices; the site then shows a notice.
    enabled: bool = False
    intro: str = Field(default="Free to join, no monthly fee, no subscription. You only pay small, clearly shown fees on some transactions; sending to another BukkaPay wallet in the same currency is free.", max_length=200)
    plans: list[Plan] = Field(default_factory=list, max_length=4)
    footnote: str = Field(default="Every fee and exchange rate is shown before you confirm. Businesses can choose an optional merchant plan; personal accounts never pay a subscription.", max_length=200)


class FaqItem(CamelModel):
    question: str = Field(min_length=3, max_length=160)
    answer: str = Field(min_length=3, max_length=1200)


class Faq(CamelModel):
    items: list[FaqItem] = Field(default_factory=lambda: [FaqItem(question=q, answer=a) for q, a in [
        ("What is BukkaPay?", "BukkaPay is a cash-free wallet for Africa. Send money free between wallets, pay shops and taxis with a QR scan, hold ZAR, BWP and USD, book flights, and — soon — pay suppliers across borders with escrow protection and border-ready receipts."),
        ("Which currencies can I hold?", "Two wallets: a local one (LB) in South African rand or Botswana pula, and an international one (IB) in US dollars. Balances are never mixed, and every exchange rate and fee is shown before you move money or pay."),
        ("What is Protected Escrow Pay?", "When you pay a supplier with escrow, your money is held safely by BukkaPay — not by the seller — until you confirm you've received the goods (or delivery is verified). If something goes wrong, our team reviews the dispute and the money goes back to you or on to the seller. Escrow is coming soon."),
        ("Can I book flights with BukkaPay?", "Yes. Search fares, add passengers exactly as on their ID or passport, and pay from a wallet in the fare's currency with your PIN. You get a booking reference straight away."),
        ("Is it available in my country?", "See the Countries page — it shows exactly where BukkaPay is live, piloting or planned, straight from our live configuration."),
        ("Who holds my money?", "Customer money is safeguarded with licensed partners: local currency and USD balances are held in custody by our regulated payments partner, separate from BukkaPay's own money. Our card issuer holds only a pooled settlement reserve for card payments. BukkaPay runs the technology on top."),
        ("How do I get a Visa card?", "Verify your ID with your South African ID or passport and your BukkaPay Visa card is issued on your USD (IB) wallet once cards launch in your country. It works for online payments everywhere Visa is accepted; you can block online payments or freeze the card at any time in the app."),
        ("Can I accept payments without a registered business?", "Yes. Street vendors, tuck shops and informal traders can start with just their verified ID, up to individual seller limits. Registered businesses verify once and have higher limits."),
        ("What does it cost?", "No monthly fee and no subscription for personal accounts. Sending to another BukkaPay wallet in the same currency is free. Moving between your wallets, withdrawing to a bank and sending abroad have small fees, always shown before you confirm."),
        ("Is BukkaPay a bank?", "No. BukkaPay is a payment technology company. Customer funds are held and settled by licensed local financial institutions in each country where we operate."),
        ("What happens if a cross-border transfer fails?", "If it can't be delivered, the full amount, including the fee, is returned to your wallet."),
        ("Why do I need to verify my identity?", "Regulations require it, and it protects you. Your limits increase as you complete verification."),
        ("How do businesses get paid out?", "Businesses request payouts to a verified bank account. A payout shows as settled only once the bank confirms it."),
        ("Are community contributions an investment?", "No. They collect money for a shared purpose and are not a savings, deposit or investment product."),
    ]], max_length=30)


SECTIONS: dict[str, type[CamelModel]] = {"settings": Settings, "home": Home, "pricing": Pricing, "faq": Faq}


def defaults() -> dict[str, dict]:
    return {key: model().model_dump(mode="json", by_alias=True) for key, model in SECTIONS.items()}


def validate(key: str, data: dict) -> dict:
    model = SECTIONS.get(key)
    if model is None:
        raise KeyError(key)
    return model.model_validate(data).model_dump(mode="json", by_alias=True)
