"""Aggregates every domain router under the exact same unprefixed `/api/...`
paths the Node backend used, so the mobile app and admin panel need zero
changes. Routers are added here as each domain lands (see the phased plan);
this file is intentionally the single place that wires the whole API surface
together.
"""

from fastapi import APIRouter

from app.api import account as account_api
from app.api import agents as agents_api
from app.api import analytics as analytics_api
from app.api import (
    auth,
    bank_partner,
    billing_link,
    card_webhooks,
    cards,
    chat,
    claim_payment,
    contribution,
    kyc,
    loyalty,
    merchant,
    merchant_plans,
    merchant_platform,
    misc,
    notification,
    payment_link,
    paynow,
    public,
    purchase_transaction,
    stitch,
    travel,
    upload,
    wallet,
    wallet_move,
    webauthn,
    yellowcard,
)
from app.api import board as board_api  # noqa: E402
from app.api import card_topup as card_topup_api
from app.api import payouts as payouts_api
from app.api import push as push_api
from app.api import support as support_api
from app.api import trade as trade_api

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(wallet.router)
api_router.include_router(yellowcard.router)
api_router.include_router(paynow.router)
api_router.include_router(card_topup_api.router)
api_router.include_router(wallet_move.router)
api_router.include_router(cards.router)
api_router.include_router(misc.router)
api_router.include_router(merchant.router)
api_router.include_router(merchant_platform.router)
api_router.include_router(merchant_plans.router)
api_router.include_router(payment_link.router)
api_router.include_router(claim_payment.router)
api_router.include_router(purchase_transaction.router)
api_router.include_router(contribution.router)
api_router.include_router(billing_link.router)
api_router.include_router(loyalty.router)
api_router.include_router(notification.router)
api_router.include_router(push_api.router)
api_router.include_router(payouts_api.router)
api_router.include_router(agents_api.router)
api_router.include_router(account_api.router)
api_router.include_router(support_api.router)
api_router.include_router(analytics_api.router)
api_router.include_router(upload.router)
api_router.include_router(webauthn.router)
api_router.include_router(stitch.router)
api_router.include_router(bank_partner.router)
api_router.include_router(kyc.router)
api_router.include_router(kyc.public_router)
from app.api import trade_compliance as trade_compliance_api  # noqa: E402

api_router.include_router(trade_compliance_api.router)
from app.api import pos as pos_api  # noqa: E402

api_router.include_router(pos_api.router)
from app.api import autopays as autopays_api  # noqa: E402
from app.api import feedback as feedback_api  # noqa: E402
from app.api import merchant_branding as merchant_branding_api  # noqa: E402
from app.api import sandbox as sandbox_api  # noqa: E402
from app.api import staff_invites as staff_invites_api  # noqa: E402

api_router.include_router(sandbox_api.router)
api_router.include_router(merchant_branding_api.router)
api_router.include_router(autopays_api.router)
api_router.include_router(feedback_api.router)
api_router.include_router(staff_invites_api.router)
api_router.include_router(travel.router)
api_router.include_router(chat.router)
api_router.include_router(public.router)
api_router.include_router(trade_api.router)
api_router.include_router(card_webhooks.router)
api_router.include_router(card_webhooks.rain_router)
api_router.include_router(card_webhooks.v1_router)
api_router.include_router(wallet_move.portfolio_router)
api_router.include_router(board_api.router)
from app.api import boardroom as boardroom_api  # noqa: E402

api_router.include_router(boardroom_api.router)
from app.api import campaigns as campaigns_api  # noqa: E402
from app.api import commerce as commerce_api  # noqa: E402
from app.api import developer as developer_api  # noqa: E402
from app.api import features as features_api  # noqa: E402
from app.api import global_payouts as global_payouts_api  # noqa: E402
from app.api import sms_webhooks  # noqa: E402

api_router.include_router(sms_webhooks.router)
api_router.include_router(features_api.router)
api_router.include_router(commerce_api.router)
api_router.include_router(campaigns_api.router)
api_router.include_router(global_payouts_api.router)
api_router.include_router(developer_api.router)

from app.api.admin import auth as admin_auth
from app.api.admin import bank_rail as admin_bank_rail
from app.api.admin import board as admin_board
from app.api.admin import cards as admin_cards
from app.api.admin import chat as admin_chat
from app.api.admin import commerce as admin_commerce
from app.api.admin import features as admin_features
from app.api.admin import feedback as admin_feedback
from app.api.admin import finance as admin_finance
from app.api.admin import fx as admin_fx
from app.api.admin import legal as admin_legal
from app.api.admin import network as admin_network
from app.api.admin import org as admin_org
from app.api.admin import plans as admin_plans
from app.api.admin import platform as admin_platform
from app.api.admin import pos as admin_pos
from app.api.admin import regulatory as admin_regulatory
from app.api.admin import revenue as admin_revenue
from app.api.admin import security as admin_security
from app.api.admin import settlements as admin_settlements
from app.api.admin import sms as admin_sms
from app.api.admin import support as admin_support
from app.api.admin import trade as admin_trade
from app.api.admin import travel as admin_travel
from app.api.admin import users as admin_users
from app.api.admin import website as admin_website

admin_router = APIRouter(prefix="/api/admin")
admin_router.include_router(admin_auth.router)
admin_router.include_router(admin_users.router)
admin_router.include_router(admin_finance.router)
admin_router.include_router(admin_platform.router)
admin_router.include_router(admin_travel.router)
admin_router.include_router(admin_chat.router)
admin_router.include_router(admin_network.router)
admin_router.include_router(admin_regulatory.router)
admin_router.include_router(admin_pos.router)
admin_router.include_router(admin_bank_rail.router)
admin_router.include_router(admin_cards.router)
admin_router.include_router(admin_website.router)
admin_router.include_router(admin_legal.router)
admin_router.include_router(admin_trade.router)
admin_router.include_router(admin_feedback.router)
admin_router.include_router(admin_security.router)
admin_router.include_router(admin_fx.router)
admin_router.include_router(admin_revenue.router)
admin_router.include_router(admin_plans.router)
admin_router.include_router(admin_settlements.router)
admin_router.include_router(admin_support.router)
admin_router.include_router(admin_org.router)
admin_router.include_router(admin_board.router)
admin_router.include_router(admin_sms.router)
admin_router.include_router(admin_features.router)
admin_router.include_router(admin_commerce.router)
admin_router.include_router(campaigns_api.admin_router)
admin_router.include_router(global_payouts_api.admin_router)
admin_router.include_router(developer_api.admin_router)
