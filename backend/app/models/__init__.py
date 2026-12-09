"""SQLAlchemy models, one module per domain. Import order matters for
Alembic autogenerate/FK resolution, so everything is re-exported here.
"""

from app.ledger.ddl import register_create_all_hooks
from app.models import (
    boardroom,  # noqa: F401  (Boardroom tables)
    commerce,  # noqa: F401  (marketplace & subscriptions)
    developer,  # noqa: F401  (API request logs, webhook deliveries)
)
from app.models.admin import AdminInvite, AdminSession, AdminUser
from app.models.bank_rail import BankAccount, BankFileImport, BankPaymentFile  # noqa: F401
from app.models.biometric import BiometricDevice, BiometricPaymentKey  # noqa: F401
from app.models.board import BoardAccessLog, BoardFinancial, BoardMember, BoardSession, BoardUpdate
from app.models.cards import (
    CardAuthorization,
    CardClearing,
    CardDispute,
    CardWalletToken,
    IssuedCard,
    TreasuryRebalanceLog,
)
from app.models.chat import ChatMessage
from app.models.claim_payment import ClaimPayment
from app.models.closure import ClosedAccount
from app.models.contact_change import ContactChangeRequest  # noqa: F401
from app.models.contribution import Contribution, ContributionGroup
from app.models.dormant import FamilyMember, SecuritySetting
from app.models.features import FeatureFlag  # noqa: F401
from app.models.feedback import Feedback, FeedbackPromptState
from app.models.gamification import Achievement, Challenge
from app.models.kyc import KycAccessLog, KycDocument, KycSubmission  # noqa: F401
from app.models.ledger import (
    CustodianBalanceSnapshot,
    FundingRequest,
    IdempotencyRecord,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    WithdrawalRequest,
)
from app.models.legal import LegalDocument, LegalDocumentVersion
from app.models.loyalty import AutoPay, AutoPayRun, Beneficiary, LoyaltyReward
from app.models.merchant import (
    BillingLink,
    Merchant,
    MerchantLogo,
    MerchantStaff,
    MerchantSubscription,
    MerchantTransaction,
)
from app.models.merchant_statements import MerchantStatementSend  # noqa: F401
from app.models.misc import Contact, PaymentRequest, PurchaseTransaction
from app.models.notification import Notification
from app.models.org import Department
from app.models.payment_link import (
    Invoice,
    InvoicePayment,
    LinkCheckout,
    PaymentLink,
    SavedPaymentLink,
)
from app.models.payouts import Payout, PayoutBatch, PayoutBatchItem, PayoutRecipient
from app.models.plans import MerchantPlan, MerchantPlanCharge, MerchantPlanSubscription  # noqa: F401
from app.models.platform import (
    ApprovalRequest,
    AuditLog,
    ComplianceCase,
    ContributionPayout,
    Country,
    CountryCurrency,
    CountryCustodian,
    Custodian,
    Enquiry,
    FeeSchedule,
    FxQuote,
    MerchantApiKey,
    MerchantQrCode,
    MerchantWebhookEndpoint,
    OutboxEvent,
    PaymentCorridor,
    PaymentProvider,
    ProviderCountry,
    ProviderWebhook,
    ReconciliationItem,
    ReconciliationRun,
    RiskEvent,
    ScreeningResult,
    TransactionLimit,
    Transfer,
)
from app.models.pos import (  # noqa: F401
    PosIntegration,
    PosPaymentSession,
    PosRefund,
    PosStore,
    PosTerminal,
)
from app.models.push import NotificationPreference, PushDevice
from app.models.reference import Currency
from app.models.regulatory import (  # noqa: F401
    AmlAlert,
    ComplianceExport,
    CrossBorderPartner,
    DsarRequest,
    GoamlSettings,
    PrivacyIncident,
)
from app.models.rental import Property, PropertyUnit, RentPayment, RentPaymentLink, Tenant
from app.models.revenue import AccountFeeCharge, Agent, AgentTransaction, PricingSetting
from app.models.security import IpBlock, SecurityEvent
from app.models.settlement import SettlementBatch, SettlementLine
from app.models.sms import SmsEvent, SmsMessage  # noqa: F401
from app.models.support import SupportTicket, TicketMessage
from app.models.trade import (
    EscrowContract,
    EscrowEvent,
    TradeInvoice,
    TradeInvoiceItem,
    TradeReceipt,
)
from app.models.trade_compliance import (  # noqa: F401
    BeneficialOwner,
    BopCode,
    ConsentRecord,
    KycKybRecord,
    TradeDocument,
    TradePayment,
    TradePaymentEvent,
)
from app.models.travel import TravelDeparture, TravelOperator, TravelRoute
from app.models.user import User, UserSession
from app.models.virtual_card import VirtualCard
from app.models.wallet import CurrencyCorridor, InternationalTransfer, Transaction, WalletCard
from app.models.webauthn import WebauthnCredential
from app.models.website import SiteContent, WaitlistSignup

register_create_all_hooks(JournalLine.__table__)

__all__ = [
    "AccountFeeCharge",
    "ClosedAccount",
    "Department",
    "BoardAccessLog",
    "BoardFinancial",
    "BoardMember",
    "BoardSession",
    "BoardUpdate",
    "Agent",
    "AgentTransaction",
    "PricingSetting",
    "SettlementBatch",
    "SettlementLine",
    "SupportTicket",
    "TicketMessage",
    "SiteContent",
    "WaitlistSignup",
    "LegalDocument",
    "LegalDocumentVersion",
    "CardAuthorization",
    "CardClearing",
    "CardDispute",
    "TreasuryRebalanceLog",
    "CardWalletToken",
    "IssuedCard",
    "Enquiry",
    "ApprovalRequest",
    "AuditLog",
    "ComplianceCase",
    "ContributionPayout",
    "Country",
    "CountryCurrency",
    "CountryCustodian",
    "Custodian",
    "FeeSchedule",
    "FxQuote",
    "MerchantApiKey",
    "MerchantQrCode",
    "MerchantWebhookEndpoint",
    "OutboxEvent",
    "PaymentCorridor",
    "PaymentProvider",
    "ProviderCountry",
    "ProviderWebhook",
    "ReconciliationItem",
    "ReconciliationRun",
    "RiskEvent",
    "ScreeningResult",
    "TransactionLimit",
    "Transfer",
    "Currency",
    "FundingRequest",
    "IdempotencyRecord",
    "JournalEntry",
    "JournalLine",
    "CustodianBalanceSnapshot",
    "TradeInvoice",
    "TradeInvoiceItem",
    "EscrowContract",
    "EscrowEvent",
    "TradeReceipt",
    "LedgerAccount",
    "WithdrawalRequest",
    "Achievement",
    "AdminSession",
    "AdminUser",
    "AdminInvite",
    "AutoPay",
    "AutoPayRun",
    "Feedback",
    "FeedbackPromptState",
    "IpBlock",
    "SecurityEvent",
    "Beneficiary",
    "BillingLink",
    "Challenge",
    "ChatMessage",
    "ClaimPayment",
    "Contact",
    "Contribution",
    "ContributionGroup",
    "CurrencyCorridor",
    "FamilyMember",
    "InternationalTransfer",
    "Invoice",
    "InvoicePayment",
    "LoyaltyReward",
    "Merchant",
    "MerchantLogo",
    "MerchantStaff",
    "MerchantSubscription",
    "MerchantTransaction",
    "Notification",
    "NotificationPreference",
    "PushDevice",
    "Payout",
    "PayoutBatch",
    "PayoutBatchItem",
    "PayoutRecipient",
    "PaymentLink",
    "PaymentRequest",
    "Property",
    "PropertyUnit",
    "PurchaseTransaction",
    "RentPayment",
    "RentPaymentLink",
    "SavedPaymentLink",
    "LinkCheckout",
    "SecuritySetting",
    "Tenant",
    "Transaction",
    "TravelDeparture",
    "TravelOperator",
    "TravelRoute",
    "User",
    "UserSession",
    "VirtualCard",
    "WalletCard",
    "WebauthnCredential",
]

from app.models import perf_indexes as _perf_indexes  # noqa: E402,F401  (attaches lookup indexes)
