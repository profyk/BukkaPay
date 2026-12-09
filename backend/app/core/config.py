from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Runtime
    env: str = Field(default="development", alias="ENV")
    port: int = Field(default=5000, alias="PORT")
    web_concurrency: int = Field(default=4, alias="WEB_CONCURRENCY")
    secret_key: str | None = Field(default=None, alias="SECRET_KEY")
    # Ledger tamper-seal key (falls back to a key derived from SECRET_KEY). Never rotate without re-sealing.
    ledger_seal_key: str | None = Field(default=None, alias="LEDGER_SEAL_KEY")
    # Card checkout for payment links paid from abroad: sandbox (dev/tests) | off (production until an
    # acquirer is contracted). app.payments.acquiring
    acquirer_env: str | None = Field(default=None, alias="ACQUIRER_ENV")
    acquirer_webhook_secret: str | None = Field(default=None, alias="ACQUIRER_WEBHOOK_SECRET")
    trusted_proxies: str = Field(default="127.0.0.1,::1", alias="TRUSTED_PROXIES")
    trusted_hosts: str = Field(default="localhost,127.0.0.1", alias="TRUSTED_HOSTS")
    # Behind Railway's edge the socket peer is the proxy; the visitor's address is in X-Real-IP. Off = use the socket.
    trust_proxy_headers: bool = Field(default=True, alias="TRUST_PROXY_HEADERS")
    # Cloudflare Turnstile secret: when set, sign-in / sign-up / forgot-password from the websites need the human check.
    turnstile_secret_key: str = Field(default="", alias="TURNSTILE_SECRET_KEY")
    # Automatic IP blocking (app.security): this many sign-in / PIN / code failures from one address in 15 minutes
    # blocks it for an hour (a day if it happens again within 24 h).
    security_autoblock_failures: int = Field(default=25, alias="SECURITY_AUTOBLOCK_FAILURES")

    # Database
    database_url: str = Field(alias="DATABASE_URL")
    external_database_url: str | None = Field(default=None, alias="EXTERNAL_DATABASE_URL")
    # Per process. Total connections = (pool + overflow) × WEB_CONCURRENCY ×
    # instances (+ workers) — keep it under the database/pooler limit.
    db_pool_size: int = Field(default=10, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=10, alias="DB_MAX_OVERFLOW")
    db_pool_timeout_seconds: int = Field(default=10, alias="DB_POOL_TIMEOUT_SECONDS")
    db_pool_recycle_seconds: int = Field(default=1800, alias="DB_POOL_RECYCLE_SECONDS")
    # Guards: a slow query or a transaction left open can't hold row locks
    # on wallets indefinitely (card authorizations must answer in ~2 s).
    db_statement_timeout_ms: int = Field(default=15000, alias="DB_STATEMENT_TIMEOUT_MS")
    db_lock_timeout_ms: int = Field(default=5000, alias="DB_LOCK_TIMEOUT_MS")
    db_idle_in_transaction_timeout_ms: int = Field(default=30000, alias="DB_IDLE_IN_TRANSACTION_TIMEOUT_MS")
    # Set when connecting through a transaction-mode pooler (PgBouncer,
    # Supabase Supavisor :6543): disables prepared-statement caching and
    # applies the timeouts per transaction instead of per connection.
    db_pgbouncer: bool = Field(default=False, alias="DB_PGBOUNCER")

    # Redis (new — powers sessions cache, rate limiting, ARQ queue)
    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")

    # Stripe
    stripe_secret_key: str | None = Field(default=None, alias="STRIPE_SECRET_KEY")
    stripe_webhook_secret: str | None = Field(default=None, alias="STRIPE_WEBHOOK_SECRET")

    # Stitch (South African instant EFT)
    stitch_client_id: str | None = Field(default=None, alias="STITCH_CLIENT_ID")
    stitch_client_secret: str | None = Field(default=None, alias="STITCH_CLIENT_SECRET")

    # Card issuing (Visa, via a licensed issuer-processor). "sandbox" in
    # development; "none" until an issuer is contracted. See app/cards/issuers.py.
    # rain (default: Visa cards on Rain, simulated until RAIN_ENV=production + key) | sandbox | paymentology | none
    card_issuer: str = Field(default="rain", alias="CARD_ISSUER")
    card_issuer_webhook_secret: str | None = Field(default=None, alias="CARD_ISSUER_WEBHOOK_SECRET")

    # ── Paymentology (virtual cards). Off unless enabled; sandbox by default.
    paymentology_enabled: bool = Field(default=False, alias="PAYMENTOLOGY_ENABLED")
    paymentology_env: Literal["sandbox", "production"] = Field(default="sandbox", alias="PAYMENTOLOGY_ENV")
    paymentology_base_url: str | None = Field(default=None, alias="PAYMENTOLOGY_BASE_URL")
    paymentology_api_key: str | None = Field(default=None, alias="PAYMENTOLOGY_API_KEY")
    paymentology_api_secret: str | None = Field(default=None, alias="PAYMENTOLOGY_API_SECRET")
    paymentology_program_id: str | None = Field(default=None, alias="PAYMENTOLOGY_PROGRAM_ID")
    paymentology_webhook_secret: str | None = Field(default=None, alias="PAYMENTOLOGY_WEBHOOK_SECRET")
    # Our answer must reach the processor within its real-time auth timeout.
    paymentology_auth_budget_ms: int = Field(default=1500, alias="PAYMENTOLOGY_AUTH_BUDGET_MS")

    # ── Onafriq (cross-border payouts). Off unless enabled; sandbox by default.
    onafriq_enabled: bool = Field(default=False, alias="ONAFRIQ_ENABLED")
    onafriq_env: Literal["sandbox", "production"] = Field(default="sandbox", alias="ONAFRIQ_ENV")
    onafriq_base_url: str | None = Field(default=None, alias="ONAFRIQ_BASE_URL")
    onafriq_client_id: str | None = Field(default=None, alias="ONAFRIQ_CLIENT_ID")
    onafriq_client_secret: str | None = Field(default=None, alias="ONAFRIQ_CLIENT_SECRET")
    onafriq_webhook_secret: str | None = Field(default=None, alias="ONAFRIQ_WEBHOOK_SECRET")
    payout_quote_ttl_seconds: int = Field(default=60, alias="PAYOUT_QUOTE_TTL_SECONDS")
    # Legacy Stitch wallet top-up/withdraw routes (replaced by Yellow Card); payment links still use Stitch.
    stitch_wallet_rails: bool | None = Field(default=None, alias="STITCH_WALLET_RAILS")  # None = auto
    # Payout rail used for bank / mobile-wallet payouts: mock | onafriq | yellowcard
    payout_rail: str = Field(default="mock", alias="PAYOUT_RAIL")
    # Sponsor-bank rail (app.banking): bank-account payouts to these countries go out in ISO 20022 payment files
    # from BukkaPay's own bank account instead of a PSP. Empty = off. e.g. "ZA,BW".
    bank_rail_countries: str = Field(default="", alias="BANK_RAIL_COUNTRIES")

    # Yellow Card Payments API (local fiat on/off-ramps). mode: mock (no keys; refused in
    # production) | sandbox | production. Docs: https://docs.yellowcard.engineering
    yellowcard_env: Literal["auto", "mock", "sandbox", "production"] = Field(default="auto", alias="YELLOWCARD_ENV")
    yellowcard_api_key: str | None = Field(default=None, alias="YELLOWCARD_API_KEY")
    yellowcard_api_secret: str | None = Field(default=None, alias="YELLOWCARD_API_SECRET")
    # Webhook signature: "hmac" = base64(HMAC-SHA256(secret, body)); "sha256" = base64(sha256(body))
    yellowcard_webhook_secret: str | None = Field(default=None, alias="YELLOWCARD_WEBHOOK_SECRET")
    yellowcard_webhook_signature: Literal["hmac", "sha256"] = Field(default="hmac",
                                                                  alias="YELLOWCARD_WEBHOOK_SIGNATURE")
    # Local deposits (ZAR/BWP) land in the USD (IB) wallet at our rate + spread, or stay local.
    yellowcard_deposit_auto_convert: bool = Field(default=False, alias="YELLOWCARD_DEPOSIT_AUTO_CONVERT")
    yellowcard_redirect_url: str = Field(default="https://app.bukkapay.com/topup?section=pending",
                                         alias="YELLOWCARD_REDIRECT_URL")

    # Zimbabwe USD mobile money (EcoCash USD, InnBucks) through a Paynow/Onafriq-style aggregator.
    zim_momo_env: Literal["mock", "sandbox", "production"] = Field(default="mock", alias="ZIM_MOMO_ENV")
    zim_momo_base_url: str | None = Field(default=None, alias="ZIM_MOMO_BASE_URL")
    zim_momo_integration_id: str | None = Field(default=None, alias="ZIM_MOMO_INTEGRATION_ID")
    zim_momo_integration_key: str | None = Field(default=None, alias="ZIM_MOMO_INTEGRATION_KEY")
    zim_momo_webhook_secret: str | None = Field(default=None, alias="ZIM_MOMO_WEBHOOK_SECRET")
    # Paynow (Zimbabwe collections: EcoCash, OneMoney, InnBucks, O'mari, cards/Zimswitch on Paynow's page).
    paynow_mode: str = Field(default="auto", alias="PAYNOW_MODE")  # auto | off | test | live (test refused in production)
    paynow_integration_id: str | None = Field(default=None, alias="PAYNOW_INTEGRATION_ID")
    paynow_integration_key: str | None = Field(default=None, alias="PAYNOW_INTEGRATION_KEY")
    paynow_auth_email: str | None = Field(default=None, alias="PAYNOW_AUTH_EMAIL")  # test mode: merchant login email
    paynow_currency: str = Field(default="USD", alias="PAYNOW_CURRENCY")  # the integration's currency
    # E2E / local only: point the Paynow client at a fake server. Ignored in production.
    paynow_api_base: str | None = Field(default=None, alias="PAYNOW_API_BASE")

    # Card top-ups (app.payments.card_topup): a hosted card checkout per country. South Africa through
    # Stitch, Botswana and the rest of Southern Africa through DPO Pay. mode: off | sandbox (refused in
    # production) | live. Each provider also needs its country coverage `live` in Admin → Network → Providers.
    card_topup_mode: str = Field(default="auto", alias="CARD_TOPUP_MODE")
    # ── Launch: secrets switch partners on (app.launch) ─────────────────────────────────────────────
    # "auto" modes above resolve at start-up: in production a partner goes live when its credentials are set,
    # otherwise it stays off / mock / sandbox. Set a mode explicitly to override.
    # Countries opened to customers on deploy (python -m app.launch sync), comma-separated.
    launch_countries: str = Field(default="ZA,BW", alias="LAUNCH_COUNTRIES")
    # Opened safeguarding trust accounts, "CC:account reference,…" (e.g. "ZA:Access ZA trust 4012…,BW:…"):
    # marks that country's primary custodian bank and its country link active on deploy.
    safeguarding_accounts: str | None = Field(default=None, alias="SAFEGUARDING_ACCOUNTS")
    # Compliance sign-off per launch country, "CC=regulator|licence model,…"
    # (e.g. "ZA=SARB|Sponsor bank (Access Bank South Africa),BW=Bank of Botswana|EPS licence").
    compliance_signoffs: str | None = Field(default=None, alias="COMPLIANCE_SIGNOFFS")
    # Card top-up fee when no admin fee rule is set (covers the acquirer's cost).
    card_topup_fee_percent: Decimal = Field(default=Decimal("3.0"), alias="CARD_TOPUP_FEE_PERCENT")
    # true: money routes refuse requests without an Idempotency-Key (428). Off until old app versions are gone.
    idempotency_required: bool = Field(default=False, alias="IDEMPOTENCY_REQUIRED")
    dpo_company_token: str | None = Field(default=None, alias="DPO_COMPANY_TOKEN")
    dpo_service_type: str | None = Field(default=None, alias="DPO_SERVICE_TYPE")  # DPO service id for wallet top-ups
    dpo_api_base: str = Field(default="https://secure.3gdirectpay.com", alias="DPO_API_BASE")
    stitch_card_webhook_secret: str | None = Field(default=None, alias="STITCH_CARD_WEBHOOK_SECRET")
    # Fraud controls. A card is "new" until it has a completed top-up older than CARD_TOPUP_NEW_CARD_DAYS.
    card_topup_new_card_days: int = Field(default=7, alias="CARD_TOPUP_NEW_CARD_DAYS")
    card_topup_new_card_daily_usd: Decimal = Field(default=Decimal("100"), alias="CARD_TOPUP_NEW_CARD_DAILY_USD")
    card_topup_daily_usd: Decimal = Field(default=Decimal("1000"), alias="CARD_TOPUP_DAILY_USD")
    card_topup_max_cards_30d: int = Field(default=3, alias="CARD_TOPUP_MAX_CARDS_30D")
    # Card-funded money can be spent (card, QR, merchants) at once, but can't leave BukkaPay
    # (withdraw, cash-out, send, send abroad, claim links) until the hold ends: the stolen-card cash-out window.
    card_topup_hold_hours_new_card: int = Field(default=72, alias="CARD_TOPUP_HOLD_HOURS_NEW_CARD")
    card_topup_hold_hours: int = Field(default=24, alias="CARD_TOPUP_HOLD_HOURS")
    # Local-currency sub-wallets per country, "CC:CCY,…". Add a country only once its safeguarding
    # (trust) account is open at the custodian bank (Access Bank in Southern Africa, Ecobank in West/East Africa).
    local_wallet_countries: str = Field(default="ZA:ZAR,BW:BWP", alias="LOCAL_WALLET_COUNTRIES")

    # Rain (Visa card issuing, USDC collateral). mode: sandbox (simulated cards, refused in
    # production) | production. The live API needs Rain's partner docs and an API key.
    rain_env: Literal["auto", "sandbox", "production"] = Field(default="auto", alias="RAIN_ENV")
    rain_api_key: str | None = Field(default=None, alias="RAIN_API_KEY")
    rain_base_url: str | None = Field(default=None, alias="RAIN_BASE_URL")
    rain_webhook_secret: str | None = Field(default=None, alias="RAIN_WEBHOOK_SECRET")
    # Smart card routing: buffer held on LB when it covers a USD shortfall (released at clearing).
    card_fx_buffer_pct: Decimal = Field(default=Decimal("1.5"), alias="CARD_FX_BUFFER_PCT")
    # Rain collateral: Rain holds only a pooled USDC reserve; client money stays in Yellow Card custody.
    rain_collateral_target_pct: Decimal = Field(default=Decimal("15"), alias="RAIN_COLLATERAL_TARGET_PCT")
    rain_collateral_min_ratio: Decimal = Field(default=Decimal("0.30"), alias="RAIN_COLLATERAL_MIN_RATIO")
    rain_collateral_address: str | None = Field(default=None, alias="RAIN_COLLATERAL_ADDRESS")
    rain_collateral_network: str = Field(default="SOL", alias="RAIN_COLLATERAL_NETWORK")
    # auto: the worker sends USDC from Yellow Card when the ratio is low | alert: admins are alerted only
    treasury_rebalance_mode: Literal["auto", "alert"] = Field(default="alert", alias="TREASURY_REBALANCE_MODE")

    # Public website (apps/website): after an admin edits content, the API
    # calls this endpoint so the site refreshes immediately.
    website_revalidate_url: str | None = Field(default=None, alias="WEBSITE_REVALIDATE_URL")
    website_revalidate_secret: str | None = Field(default=None, alias="WEBSITE_REVALIDATE_SECRET")
    # The account Stitch Instant EFT top-ups are paid into: the South African safeguarding trust account
    # at Access Bank South Africa once it's open (confirm Stitch's bankId for Access Bank with Stitch).
    bukkapay_account_name: str = Field(default="BukkaPay (Pty) Ltd", alias="BUKKAPAY_ACCOUNT_NAME")
    bukkapay_bank_id: str = Field(default="fnb", alias="BUKKAPAY_BANK_ID")
    bukkapay_account_number: str | None = Field(default=None, alias="BUKKAPAY_ACCOUNT_NUMBER")
    bukkapay_branch_code: str | None = Field(default=None, alias="BUKKAPAY_BRANCH_CODE")

    # WebAuthn / passkeys
    webauthn_rp_id: str = Field(default="localhost", alias="WEBAUTHN_RP_ID")
    webauthn_origin: str = Field(default="http://localhost:5000", alias="WEBAUTHN_ORIGIN")

    # Admin
    admin_api_key: str | None = Field(default=None, alias="ADMIN_API_KEY")
    admin_allowed_origins: str = Field(default="", alias="ADMIN_ALLOWED_ORIGINS")

    # Third-party platform integrations
    supabase_url: str | None = Field(default=None, alias="SUPABASE_URL")
    supabase_anon_key: str | None = Field(default=None, alias="SUPABASE_ANON_KEY")
    supabase_service_role_key: str | None = Field(default=None, alias="SUPABASE_SERVICE_ROLE_KEY")
    resend_api_key: str | None = Field(default=None, alias="RESEND_API_KEY")
    # Push notifications: Web Push (VAPID) for the web app, Expo for the phone apps.
    vapid_public_key: str | None = Field(default=None, alias="VAPID_PUBLIC_KEY")
    vapid_private_key: str | None = Field(default=None, alias="VAPID_PRIVATE_KEY")
    vapid_subject: str = Field(default="mailto:support@bukkapay.com", alias="VAPID_SUBJECT")
    expo_access_token: str | None = Field(default=None, alias="EXPO_ACCESS_TOKEN")
    # Sanctions / PEP screening (OpenSanctions hosted API or self-hosted yente).
    screening_api_url: str | None = Field(default=None, alias="SCREENING_API_URL")
    screening_api_key: str | None = Field(default=None, alias="SCREENING_API_KEY")
    screening_dataset: str = Field(default="default", alias="SCREENING_DATASET")
    # FATF "call for action" jurisdictions; transfers touching them are flagged.
    high_risk_countries: str = Field(default="KP,IR,MM", alias="HIGH_RISK_COUNTRIES")
    resend_from_email: str | None = Field(default="noreply@bukkapay.com", alias="RESEND_FROM_EMAIL")
    # SMS (mobile number verification codes) via BulkSMS: an API token from BulkSMS →
    # Settings → API Tokens. Sender ID is optional (needs BulkSMS approval); without one
    # messages go from a BulkSMS reply number. Routing group: ECONOMY / STANDARD / PREMIUM.
    bulksms_token_id: str | None = Field(default=None, alias="BULKSMS_TOKEN_ID")
    bulksms_token_secret: str | None = Field(default=None, alias="BULKSMS_TOKEN_SECRET")
    bulksms_sender: str | None = Field(default=None, alias="BULKSMS_SENDER")
    bulksms_routing_group: str | None = Field(default=None, alias="BULKSMS_ROUTING_GROUP")
    # Secret part of the delivery-report URL set in BulkSMS → Settings → Webhooks
    # (BulkSMS doesn't sign webhooks): {API_BASE_URL}/api/webhooks/bulksms/<secret>.
    bulksms_webhook_secret: str | None = Field(default=None, alias="BULKSMS_WEBHOOK_SECRET")
    # Help desk: replies come from (and customers write to) this address; inbound mail is
    # POSTed to /api/webhooks/support-email signed with SUPPORT_INBOUND_SECRET.
    support_email: str = Field(default="support@bukkapay.com", alias="SUPPORT_EMAIL")
    support_inbound_secret: str | None = Field(default=None, alias="SUPPORT_INBOUND_SECRET")
    bank_partner_api_url: str | None = Field(default=None, alias="BANK_PARTNER_API_URL")
    bank_partner_api_key: str | None = Field(default=None, alias="BANK_PARTNER_API_KEY")
    bank_partner_account_id: str | None = Field(default=None, alias="BANK_PARTNER_ACCOUNT_ID")
    bank_partner_webhook_secret: str | None = Field(default=None, alias="BANK_PARTNER_WEBHOOK_SECRET")
    google_client_id: str | None = Field(default=None, alias="GOOGLE_CLIENT_ID")
    google_client_secret: str | None = Field(default=None, alias="GOOGLE_CLIENT_SECRET")
    # Extra Google OAuth client IDs accepted as token audience (comma-separated):
    # the Android, iOS and web clients each sign tokens for their own ID.
    google_client_ids: str | None = Field(default=None, alias="GOOGLE_CLIENT_IDS")
    # Sign in with Apple audiences (comma-separated): the iOS bundle ID and
    # the web Services ID.
    apple_client_ids: str | None = Field(default=None, alias="APPLE_CLIENT_IDS")

    # Encryption / signing
    card_data_key: str | None = Field(default=None, alias="CARD_DATA_KEY")  # Fernet key
    sandbox_webhook_secret: str = Field(default="sandbox-dev-secret", alias="SANDBOX_WEBHOOK_SECRET")
    # Seconds before the sandbox rail auto-confirms settlement (0 = immediately via worker).
    sandbox_settlement_delay_seconds: int = Field(default=5, alias="SANDBOX_SETTLEMENT_DELAY_SECONDS")
    public_web_url: str = Field(default="http://localhost:3000", alias="PUBLIC_WEB_URL")
    merchant_web_url: str = Field(default="https://merchant.bukkapay.com", alias="MERCHANT_WEB_URL")
    # Flights: Duffel airline API (https://duffel.com). Unset = only BukkaPay's own inventory.
    duffel_access_token: str | None = Field(default=None, alias="DUFFEL_ACCESS_TOKEN")
    # Treasury rebalancing (Yellow Card) and KYC (Smile ID); unset = not connected.
    # (YELLOWCARD_API_KEY / YELLOWCARD_API_SECRET are declared once, above.)
    yellowcard_base_url: str = Field(default="https://sandbox.api.yellowcard.io", alias="YELLOWCARD_BASE_URL")
    smile_id_partner_id: str | None = Field(default=None, alias="SMILE_ID_PARTNER_ID")
    smile_id_api_key: str | None = Field(default=None, alias="SMILE_ID_API_KEY")
    smile_id_sandbox: bool = Field(default=True, alias="SMILE_ID_SANDBOX")
    # Identity verification (app.kyc): auto → Smile ID when its keys are set (production: only with
    # SMILE_ID_SANDBOX=false), otherwise photos reviewed by the compliance team. Or set manual / smileid.
    kyc_provider: str = Field(default="auto", alias="KYC_PROVIDER")
    # Shown on Smile ID's capture screens (partner_details).
    smile_id_logo_url: str = Field(default="https://bukkapay.com/icon.png", alias="SMILE_ID_LOGO_URL")
    smile_id_policy_url: str = Field(default="https://bukkapay.com/legal/privacy-policy", alias="SMILE_ID_POLICY_URL")
    # FICA: CDD records kept for this many years after the relationship ends (at least 5); POPIA: then destroyed.
    kyc_retention_years: int = Field(default=5, alias="KYC_RETENTION_YEARS")
    # Identity photos uploaded but never submitted are destroyed after this many days (POPIA minimality).
    kyc_orphan_upload_days: int = Field(default=30, alias="KYC_ORPHAN_UPLOAD_DAYS")
    # Trade compliance (app.trade_compliance). Amounts in ZAR.
    # Tier 1 (basic individual): local wallet and trade payments per day / month.
    tier1_daily_limit_zar: Decimal = Field(default=Decimal("5000"), alias="TIER1_DAILY_LIMIT_ZAR")
    tier1_monthly_limit_zar: Decimal = Field(default=Decimal("25000"), alias="TIER1_MONTHLY_LIMIT_ZAR")
    # SARB allowances for individuals per calendar year: single discretionary allowance, and the foreign investment
    # allowance that needs a SARS Tax Compliance Status PIN. Confirm current figures with the Authorised Dealer.
    sarb_sda_zar: Decimal = Field(default=Decimal("1000000"), alias="SARB_SDA_ZAR")
    sarb_fia_zar: Decimal = Field(default=Decimal("10000000"), alias="SARB_FIA_ZAR")
    # Trade payments at or above this go to enhanced due diligence unless pre-approved (never hard-blocked).
    trade_edd_threshold_zar: Decimal = Field(default=Decimal("1000000"), alias="TRADE_EDD_THRESHOLD_ZAR")
    # Advance import payments: days to provide the bill of lading / airway bill and SARS SAD 500 after paying.
    # Set this to the period the Authorised Dealer's import-verification rules require.
    customs_docs_due_days: int = Field(default=120, alias="CUSTOMS_DOCS_DUE_DAYS")
    # Beneficial ownership: natural persons holding at least this share (%). 5 follows the Companies Act
    # beneficial-ownership register (2023); keep it at or below what the FIC / sponsor bank require.
    beneficial_ownership_threshold_percent: Decimal = Field(default=Decimal("5"),
                                                            alias="BENEFICIAL_OWNERSHIP_THRESHOLD_PERCENT")
    # Admin panel origin, used in admin invitation links.
    admin_web_url: str = Field(default="https://admin.bukkapay.com", alias="ADMIN_WEB_URL")
    board_web_url: str = Field(default="https://board.bukkapay.com", alias="BOARD_WEB_URL")

    # CORS
    allowed_origins: str = Field(default="", alias="ALLOWED_ORIGINS")

    # URLs
    api_base_url: str = Field(default="http://localhost:5000", alias="API_BASE_URL")
    app_url: str = Field(default="http://localhost:8081", alias="APP_URL")
    # Public pages (payment links, claims, trade invoices): a separate app.
    pay_web_url: str = Field(default="https://pay.bukkapay.com", alias="PAY_WEB_URL")

    @property
    def is_production(self) -> bool:
        return self.env.lower() == "production"

    @property
    def is_sandbox(self) -> bool:
        """The public developer sandbox (ENV=sandbox): its own database, test money only, every payment provider on
        mock or test. Not production, so test API keys work, but it keeps production's security rules for admins,
        secrets and hosts (see `strict`)."""
        return self.env.lower() == "sandbox"

    @property
    def strict(self) -> bool:
        """Production security rules: production, and the public sandbox."""
        return self.is_production or self.is_sandbox

    @property
    def allowed_origins_list(self) -> list[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        if not self.is_production:
            return origins or [
                "http://localhost:3000",
                "http://localhost:8081",
                "http://127.0.0.1:3000",
                "http://127.0.0.1:8081",
            ]
        return origins

    @property
    def admin_allowed_origins_list(self) -> list[str]:
        return [o.strip() for o in self.admin_allowed_origins.split(",") if o.strip()]

    @property
    def trusted_proxies_list(self) -> list[str]:
        return [o.strip() for o in self.trusted_proxies.split(",") if o.strip()]

    @property
    def trusted_hosts_list(self) -> list[str]:
        hosts = [o.strip() for o in self.trusted_hosts.split(",") if o.strip()]
        if not hosts:
            return ["localhost", "127.0.0.1"]
        return hosts

    @property
    def sqlalchemy_database_url(self) -> str:
        url = self.database_url or self.external_database_url
        if not url:
            raise RuntimeError("DATABASE_URL or EXTERNAL_DATABASE_URL must be set")
        # normalize postgres:// -> postgresql+asyncpg://
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+asyncpg://", 1)
        elif url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return url

    @model_validator(mode="after")
    def validate_security_profile(self):
        if self.strict:
            import os

            if not os.environ.get("OWNER_EMAIL"):
                raise ValueError("Production requires OWNER_EMAIL (the platform owner's admin email, the sole super "
                                 "admin; see app/governance/owner.py)")
            required = [
                "database_url",
                "secret_key",
                "redis_url",
                "admin_api_key",
                "allowed_origins",
                "card_data_key",
            ]
            missing = [name for name in required if not getattr(self, name)]
            if missing:
                raise ValueError(
                    "Production requires secure secrets and CORS settings: "
                    + ", ".join(missing)
                )
        return self

    @model_validator(mode="after")
    def sandbox_never_live(self):
        """The sandbox must never reach a live payment, card, KYC or SMS provider: refuse to start if one is set."""
        if not self.is_sandbox:
            return self
        live = {
            "YELLOWCARD_ENV": self.yellowcard_env == "production",
            "RAIN_ENV": self.rain_env == "production",
            "PAYMENTOLOGY_ENV": self.paymentology_env == "production",
            "ONAFRIQ_ENV": self.onafriq_env == "production",
            "ZIM_MOMO_ENV": self.zim_momo_env == "production",
            "PAYNOW_MODE": (self.paynow_mode or "").lower() == "live",
            "CARD_TOPUP_MODE": (self.card_topup_mode or "").lower() == "live",
            "ACQUIRER_ENV": (self.acquirer_env or "").lower() == "live",
            "STITCH_WALLET_RAILS": bool(self.stitch_wallet_rails),
            "SMILE_ID_SANDBOX": bool(self.smile_id_partner_id) and not self.smile_id_sandbox,
            "BULKSMS_TOKEN_ID": bool(self.bulksms_token_id),
        }
        bad = sorted(k for k, on in live.items() if on)
        if bad:
            raise ValueError("The sandbox can't use live providers; unset or switch to test: " + ", ".join(bad))
        return self


    @model_validator(mode="after")
    def resolve_auto_modes(self):
        """`auto` → live in production when the partner's credentials are set; otherwise the safe default.
        Explicit values are left alone."""
        prod = self.is_production
        if self.yellowcard_env == "auto":
            self.yellowcard_env = "production" if prod and self.yellowcard_api_key and self.yellowcard_api_secret \
                else "mock"
        if self.rain_env == "auto":
            self.rain_env = "production" if prod and self.rain_api_key else "sandbox"
        if (self.paynow_mode or "auto").lower() == "auto":
            self.paynow_mode = "live" if prod and self.paynow_integration_id and self.paynow_integration_key else "off"
        if (self.card_topup_mode or "auto").lower() == "auto":
            self.card_topup_mode = "live" if prod and self.dpo_company_token and self.dpo_service_type else "off"
        if not self.acquirer_env and prod and self.card_topup_mode == "live":
            self.acquirer_env = "live"  # payment links take cards wherever top-ups do
        if (self.kyc_provider or "auto").lower() == "auto":
            smile = bool(self.smile_id_partner_id and self.smile_id_api_key)
            self.kyc_provider = "smileid" if smile and (not prod or not self.smile_id_sandbox) else "manual"
        if self.kyc_retention_years < 5:
            raise ValueError("KYC_RETENTION_YEARS must be at least 5 (FICA record keeping)")
        if self.stitch_wallet_rails is None:
            self.stitch_wallet_rails = bool(prod and self.stitch_client_id and self.stitch_client_secret
                                            and self.bukkapay_account_number)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
