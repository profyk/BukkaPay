from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user_id, get_optional_user_id
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.rate_limit import rate_limit
from app.db.deps import get_db
from app.integrations.pdf import generate_invoice_pdf
from app.models.user import User
from app.schemas.base import CamelModel
from app.schemas.payment_link import (
    CreatePaymentLinkRequest,
    InvoicePaymentResponse,
    InvoiceResponse,
    PaymentLinkResponse,
    PayWalletRequest,
    PayWalletResponse,
)
from app.services import payment_link_service, pin_service

router = APIRouter(prefix="/api", tags=["payment-links"])


def _to_response(link, *, invoice=None, payments=None, sender_name=None, direction=None) -> PaymentLinkResponse:
    payload = PaymentLinkResponse.model_validate(link)
    payload.invoice = invoice
    payload.payments = payments
    payload.sender_name = sender_name
    payload.direction = direction
    payload.payment_url = payment_link_service.payment_url(link.id)
    from app.payments import acquiring

    # Cards for personal and merchant links alike (merchant links settle to the merchant, less its fee).
    payload.card_checkout = (acquiring.available() and link.destination != "bank"
                             and acquiring.currency_supported(link.currency))
    payload.card_checkout_mode = acquiring.mode() if payload.card_checkout else None
    return payload


@router.post("/payment-links", status_code=201)
async def create_payment_link(
    body: CreatePaymentLinkRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> PaymentLinkResponse:
    link, invoice = await payment_link_service.create_payment_link(
        db, user_id, amount=body.amount, currency=body.currency, description=body.description,
        allow_partial_payment=body.allow_partial_payment, minimum_payment=body.minimum_payment,
        type=body.type, region=body.region, sub_region=body.sub_region, destination=body.destination,
        bank_details=body.bank_details, business_name=body.business_name, business_logo=body.business_logo,
        invoice=body.invoice.model_dump(by_alias=True) if body.invoice else None,
        payer_country=body.payer_country, receive_in=body.receive_in,
    )
    return _to_response(link, invoice=invoice)


class FxQuoteIn(CamelModel):
    payer_country: str
    receive_in: str | None = None
    amount: str


@router.post("/payment-links/fx-quote")
async def payment_link_fx_quote(body: FxQuoteIn, user_id=Depends(get_current_user_id),
                                db: AsyncSession = Depends(get_db)) -> dict:
    """Before creating a link: what the payer pays in, and roughly what lands in the chosen wallet."""
    from app.ledger import posting
    from app.network import fees
    from app.payments import link_fx

    owner = await db.get(User, user_id)
    pay_ccy = await link_fx.payer_currency(db, body.payer_country)
    recv = await link_fx.receive_currency(db, owner, body.receive_in)
    amount = posting.parse_amount(body.amount)
    conv = await link_fx.convert(db, pay_ccy, recv, amount, country=owner.residence_country if owner else None)
    fee = await fees.compute(db, "payment_link", conv.receive, currency=recv, country=owner.residence_country)
    return {"payerCurrency": pay_ccy, "receiveCurrency": recv, "amount": str(amount), "rate": str(conv.rate),
            "conversionFee": str(conv.spread), "linkFee": str(fee.fee),
            "estimatedReceive": str(conv.receive - fee.fee), "cardCheckout": _card_available()}


def _card_available() -> bool:
    from app.payments import acquiring

    return acquiring.available()


class CheckoutIn(CamelModel):
    amount: str | None = None
    payer_name: str | None = None
    payer_email: str | None = None


@router.post("/payment-links/{link_id}/checkout", status_code=201,
             dependencies=[Depends(rate_limit("link-checkout", 20, 600))])
async def start_card_checkout(link_id: str, body: CheckoutIn, db: AsyncSession = Depends(get_db)) -> dict:
    """Anyone with the link: start a hosted card checkout (card details are entered on the acquirer's page)."""
    from app.payments import acquiring

    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    if link.destination == "bank":
        raise ApiError("This link can't be paid by card", status_code=409)
    link = await payment_link_service.lock_link(db, link.id)
    amount = payment_link_service.validate_link_amount(link, body.amount)
    co = await acquiring.start(db, link, amount, payer_name=body.payer_name, payer_email=body.payer_email)
    return {"reference": co.reference, "amount": str(co.amount), "currency": co.currency,
            "mode": "live" if co.redirect_url else co.provider, "redirectUrl": co.redirect_url, "status": co.status}


@router.get("/payment-links/{link_id}/checkout/{reference}")
async def card_checkout_status(link_id: str, reference: str, db: AsyncSession = Depends(get_db)) -> dict:
    from app.models.payment_link import LinkCheckout
    from app.payments import acquiring

    co = (await db.execute(select(LinkCheckout).where(LinkCheckout.reference == reference))).scalar_one_or_none()
    if co is None or str(co.payment_link_id) != link_id:
        raise ApiError("Checkout not found", status_code=404)
    if co.status == "pending" and co.redirect_url:
        await acquiring.refresh_live(db, reference)  # the payer is back from the card page: ask the acquirer
        await db.refresh(co)
    return {"reference": co.reference, "status": co.status, "amount": str(co.amount), "currency": co.currency}


@router.post("/webhooks/acquirer/{acquirer}", dependencies=[Depends(rate_limit("acquirer-hook", 600, 60))])
async def acquirer_notification(acquirer: str, ref: str = "", db: AsyncSession = Depends(get_db)) -> dict:
    """Live acquirers (Stitch, DPO Pay): a notification only triggers a server-side check of our own checkout."""
    from app.integrations import card_acquirers
    from app.payments import acquiring

    if acquirer not in set(card_acquirers.COUNTRY_ACQUIRER.values()):
        raise ApiError("Not found", status_code=404)
    if not ref.startswith("CHK-"):
        return {"status": "ignored"}
    return {"status": await acquiring.refresh_live(db, ref)}


@router.post("/dev/payment-links/checkout/{reference}/simulate")
async def simulate_card_checkout(reference: str, paid: bool = True, db: AsyncSession = Depends(get_db)) -> dict:
    """Sandbox only (never in production): the acquirer confirms (or declines) the card payment."""
    from app.payments import acquiring

    if get_settings().is_production or acquiring.mode() != "sandbox":
        raise ApiError("Not found", status_code=404)
    return {"status": await acquiring.complete(db, reference, paid=paid, provider_reference="sandbox")}


@router.post("/webhooks/acquirer")
async def acquirer_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """Signed confirmation from the card acquirer: {reference, status: paid|failed, providerReference}."""
    import json as _json

    from app.payments import acquiring

    raw = await request.body()
    if not acquiring.verify(raw, request.headers.get("X-Acquirer-Signature")):
        raise ApiError("Invalid signature", status_code=401)
    try:
        data = _json.loads(raw)
        ref, status = str(data["reference"]), str(data["status"])
    except (ValueError, KeyError) as e:
        raise ApiError("Malformed event", status_code=400) from e
    return {"status": await acquiring.complete(db, ref, paid=status == "paid",
                                               provider_reference=data.get("providerReference"))}


@router.get("/payment-links")
async def list_payment_links(
    user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[PaymentLinkResponse]:
    created = await payment_link_service.get_links_by_user(db, user_id)
    received = await payment_link_service.get_saved_links(db, user_id)
    return [
        *[_to_response(link, direction="sent") for link in created],
        *[_to_response(link, direction="received") for link in received],
    ]


@router.post("/payment-links/{link_id}/save")
async def save_payment_link(
    link_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> dict:
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    await payment_link_service.save_link(db, user_id, link.id)
    return {"success": True}


@router.delete("/payment-links/{link_id}/save")
async def unsave_payment_link(
    link_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> dict:
    await payment_link_service.unsave_link(db, user_id, link_id)
    return {"success": True}


@router.delete("/payment-links/{link_id}")
async def delete_payment_link(
    link_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> dict:
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    if link.sender_id != user_id:
        raise ApiError("You can only delete your own payment links", status_code=403)
    from app.contributions import campaigns

    if await campaigns.for_link(db, link.id) is not None:
        raise ApiError("This is a contribution link: end it from Contributions instead", status_code=409)
    await payment_link_service.delete_payment_link(db, link)
    return {"success": True}


@router.post("/payment-links/{link_id}/cancel")
async def cancel_payment_link(
    link_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> PaymentLinkResponse:
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    if link.sender_id != user_id:
        raise ApiError("You can only cancel your own payment links", status_code=403)
    link = await payment_link_service.cancel_payment_link(db, link)
    return _to_response(link, direction="sent")


@router.get("/payment-links/{link_id}", dependencies=[Depends(rate_limit("public-link", 120, 60))])
async def get_payment_link(link_id: str, user_id=Depends(get_optional_user_id),
                           db: AsyncSession = Depends(get_db)) -> PaymentLinkResponse:
    """Anyone with the link sees what they need to pay it. Only the owner
    sees who paid, the payout bank details and the billed customer's
    contact details: a forwarded link never leaks other people's data."""
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    invoice = await payment_link_service.get_invoice_by_link(db, link.id)
    sender_result = await db.execute(select(User).where(User.id == link.sender_id))
    sender = sender_result.scalar_one_or_none()
    if user_id is not None and user_id == link.sender_id:
        payments = await payment_link_service.get_payments_by_link(db, link.id)
        return _to_response(link, invoice=invoice, payments=payments,
                            sender_name=sender.name if sender else "BukkaPay User")
    public = _to_response(link, invoice=invoice, sender_name=sender.name if sender else "BukkaPay User")
    from app.contributions import campaigns

    group = await campaigns.for_link(db, link.id)
    if group is not None:  # a campaign: who the money goes to, where it lands, the fee and the end date
        public.campaign = await campaigns.public_view(db, group)
    from app.payments import paynow_service

    public.paynow = await paynow_service.link_options(db, link)
    public.sender_id = None
    public.bank_details = None
    public.payments = None
    if public.invoice is not None:
        public.invoice = InvoiceResponse.model_validate(invoice).model_copy(
            update={"customer_email": None, "customer_phone": None})
    return public


@router.post("/payment-links/{link_id}/pay-wallet", dependencies=[Depends(rate_limit("payment", 30, 60))])
async def pay_with_wallet(
    link_id: str, body: PayWalletRequest, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> PayWalletResponse:
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    await pin_service.verify_pin(db, user_id, body.pin)
    result = await payment_link_service.pay_with_wallet(db, link, user_id, body.amount)
    return PayWalletResponse.model_validate(result)


@router.get("/payment-links/{link_id}/invoice/pdf", dependencies=[Depends(rate_limit("public-link", 120, 60))])
async def download_invoice_pdf(link_id: str, user_id=Depends(get_optional_user_id),
                               db: AsyncSession = Depends(get_db)) -> Response:
    from types import SimpleNamespace

    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    invoice = await payment_link_service.get_invoice_by_link(db, link.id)
    sender_result = await db.execute(select(User).where(User.id == link.sender_id))
    sender = sender_result.scalar_one_or_none()
    if user_id is not None and user_id == link.sender_id:
        payments = await payment_link_service.get_payments_by_link(db, link.id)
    else:
        # Same rule as the public JSON view: no payers, no customer contact
        # details, and not the owner's personal email.
        payments = []
        if invoice is not None:
            fields = {c.key: getattr(invoice, c.key) for c in invoice.__table__.columns}
            invoice = SimpleNamespace(**{**fields, "customer_email": None, "customer_phone": None})
        sender = SimpleNamespace(name=sender.name, email=None) if sender else None

    pdf_bytes = generate_invoice_pdf(link=link, invoice=invoice, sender=sender, payments=payments)
    filename = f"invoice-{str(link.id)[:8]}.pdf"
    return Response(
        content=pdf_bytes, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/payment-links/{link_id}/payments")
async def list_link_payments(
    link_id: str, user_id=Depends(get_current_user_id), db: AsyncSession = Depends(get_db)
) -> list[InvoicePaymentResponse]:
    link = await payment_link_service.get_payment_link(db, link_id)
    if link is None:
        raise ApiError("Payment link not found", status_code=404)
    if link.sender_id != user_id:
        raise ApiError("Access denied", status_code=403)
    payments = await payment_link_service.get_payments_by_link(db, link.id)
    return [InvoicePaymentResponse.model_validate(p) for p in payments]


