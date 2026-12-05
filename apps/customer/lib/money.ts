/**
 * Money in, money out and moves between your own wallets.
 *
 * Bank top-ups and withdrawals go through Stitch (South African banks, ZAR).
 * The app asks the API whether Stitch is switched on before showing a form,
 * so nobody fills one in for a service that can't run yet.
 */
import { API_BASE } from "./config";
import { getAuthHeader } from "./auth";
import { newIdempotencyKey, requestKey } from "./api";

export type Bank = { id: string; name: string };
export type MoneyError = Error & { code?: string; balance?: string; needed?: string; currency?: string };

async function call<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  // Every money request carries an Idempotency-Key, so a double tap or a retried request runs once.
  const key = headers["Idempotency-Key"] ? {} : requestKey(method, path, body);
  const res = await fetch(API_BASE + path, {
    method,
    headers: { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...key, ...headers, ...(await getAuthHeader()) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err: MoneyError = new Error(data.error || data.detail?.[0]?.msg || "Something went wrong");
    Object.assign(err, { code: data.code, balance: data.balance, needed: data.needed, currency: data.currency });
    throw err;
  }
  return data as T;
}

/** True when the error means "top up first" (empty or short wallet). */
export const needsTopUp = (e: unknown) => ["no_funds", "insufficient_funds"].includes((e as MoneyError)?.code ?? "");

/** Bank / mobile-money options for the customer's own country (each country uses its own banks). */
export type BankingOption = {
  provider: string; name: string; capability: string; method: "bank" | "mobile_money" | "card";
  currencies: string[]; status: "available" | "coming_soon"; route: string | null;
};
export type BankingOptions = { country: string | null; currency: string | null; topUp: BankingOption[]; withdraw: BankingOption[] };
export const bankingOptions = () =>
  call<BankingOptions>("GET", "/api/wallet/banking-options")
    .catch(() => ({ country: null, currency: null, topUp: [], withdraw: [] } as BankingOptions));

export const bankRailStatus = () => call<{ configured: boolean }>("GET", "/api/stitch/status").catch(() => ({ configured: false }));
export const fetchBanks = () => call<{ banks: Bank[] }>("GET", "/api/stitch/banks").then((r) => r.banks || []).catch(() => [] as Bank[]);

export const startBankTopUp = (walletCardId: string, amount: string) =>
  call<{ paymentRequestId: string; paymentUrl: string }>("POST", "/api/wallet/topup/stitch", { walletCardId, amount, currency: "ZAR" });

export const checkBankTopUp = (paymentRequestId: string, walletCardId: string, amount: string) =>
  call<{ status: "pending" | "completed" | "review" | "failed" }>("POST", "/api/wallet/topup/stitch/verify", { paymentRequestId, walletCardId, amount });

export type BankDetails = { bankId: string; bankName: string; accountNumber: string; accountName: string; accountType: "savings" | "current" | "transmission" };

export const withdrawToBank = (walletCardId: string, amount: string, bank: BankDetails, pin: string) =>
  call<{ message?: string; status: string; reference?: string; newBalance?: string; fee?: string }>(
    "POST", "/api/wallet/withdraw/stitch",
    { walletCardId, amount, currency: "ZAR", bankId: bank.bankId, accountNumber: bank.accountNumber, accountType: bank.accountType, accountName: bank.accountName, pin },
    { "Idempotency-Key": newIdempotencyKey() },
  );

export const moveBetweenOwn = (fromCardId: string, toCardId: string, amount: string, pin: string) =>
  call<{ amount: string; currency: string; reference: string }>("POST", "/api/wallets/move", { fromCardId, toCardId, amount, pin },
    { "Idempotency-Key": newIdempotencyKey() });

/** Last bank used for withdrawals, remembered on this device only (no PIN, no secrets). */
const SAVED_BANK = "withdraw_bank";
export async function savedBank(): Promise<BankDetails | null> {
  try {
    const AsyncStorage = (await import("@react-native-async-storage/async-storage")).default;
    const raw = await AsyncStorage.getItem(SAVED_BANK);
    return raw ? (JSON.parse(raw) as BankDetails) : null;
  } catch { return null; }
}
export async function rememberBank(b: BankDetails) {
  try {
    const AsyncStorage = (await import("@react-native-async-storage/async-storage")).default;
    await AsyncStorage.setItem(SAVED_BANK, JSON.stringify(b));
  } catch {}
}

export const maskAccount = (n: string) => (n.length > 4 ? `•••• ${n.slice(-4)}` : n);

// ── Yellow Card (top-ups and withdrawals in the customer's own country) ─────

export type YcNetwork = { id: string; name: string; channelType: "bank" | "momo" };
export type YcOptions = {
  available: boolean; country: string; currency?: string; reason?: string;
  channels: { id: string; rampType: "deposit" | "withdraw"; channelType: "bank" | "momo"; min?: number; max?: number }[];
  networks: YcNetwork[];
};
export const ycOptions = () =>
  call<YcOptions>("GET", "/api/wallet/yellowcard/options")
    .catch(() => ({ available: false, country: "", channels: [], networks: [] } as YcOptions));

export type YcTopUp = {
  reference: string; status: string; amount: string; currency: string; creditCurrency: string;
  redirectUrl?: string | null; bankInfo?: Record<string, string> | null; channel: string;
};
export const startYcTopUp = (amount: string, channel: "bank" | "momo" = "bank", momoNumber?: string, networkId?: string) =>
  call<YcTopUp>("POST", "/api/wallet/topup/yellowcard", { amount, channel, momoNumber, networkId },
    { "Idempotency-Key": newIdempotencyKey() });
export const ycTopUpStatus = (reference: string) =>
  call<{ reference: string; status: "pending" | "completed" | "failed" | "review"; amount: string; currency: string;
         creditCurrency: string; credited: string | null }>("GET", `/api/wallet/topup/yellowcard/${encodeURIComponent(reference)}`);

export type YcWithdrawQuote = { payoutAmount: string; payoutCurrency: string; debit: string; fee: string; total: string;
                                walletCurrency: string; rate: string | null };
export const ycWithdrawQuote = (walletId: string, amount: string) =>
  call<YcWithdrawQuote>("POST", "/api/wallet/withdraw/yellowcard/quote", { walletId, amount });
export const ycWithdraw = (p: { walletId: string; amount: string; channel: "bank" | "momo"; accountNumber: string;
                                accountName: string; networkId: string; bankName?: string; pin: string }) =>
  call<{ reference: string; status: string; payoutAmount: string; payoutCurrency: string; debited: string; fee: string }>(
    "POST", "/api/wallet/withdraw/yellowcard", p, { "Idempotency-Key": newIdempotencyKey() });

// ── Move between the LB (local) and IB (USD) wallets: market rate, fee on top ──

export type MoveQuote = { fromCurrency: string; toCurrency: string; amount: string; fee: string; total: string;
                          rate: string; receive: string; rateSource: "market" | "admin" };
export const moveQuote = (fromCurrency: string, toCurrency: string, amount: string) =>
  call<MoveQuote>("POST", "/api/wallets/move-currency/quote", { fromCurrency, toCurrency, amount });
export const moveCurrency = (fromCurrency: string, toCurrency: string, amount: string, expectedReceive: string, pin: string) =>
  call<MoveQuote & { reference: string }>("POST", "/api/wallets/move-currency",
    { fromCurrency, toCurrency, amount, expectedReceive, pin }, { "Idempotency-Key": newIdempotencyKey() });

// ─── Paynow (Zimbabwe): EcoCash, OneMoney, InnBucks, O'mari, or card on Paynow's page ───
export type PaynowMethod = "ecocash" | "onemoney" | "innbucks" | "omari" | "web";
export type PaynowStart = {
  reference: string; status: string; amount: string; currency: string; method: PaynowMethod;
  redirectUrl: string | null; instructions?: string | null; needsOtp?: boolean;
  innbucks?: { code: string; expires: string | null; deepLink: string };
};
export const startPaynowTopUp = (amount: string, method: PaynowMethod, phone?: string) =>
  call<PaynowStart>("POST", "/api/wallet/topup/paynow", { amount, method, phone });
export const paynowTopUpStatus = (reference: string) =>
  call<{ reference: string; status: string; amount: string; currency: string; credited: string | null }>(
    "GET", `/api/wallet/topup/paynow/${encodeURIComponent(reference)}`);
export const sendPaynowOtp = (reference: string, otp: string) =>
  call<{ status: string }>("POST", `/api/paynow/${encodeURIComponent(reference)}/otp`, { otp });

/** Card top-ups across Southern Africa (Stitch in South Africa, DPO Pay in Botswana and the region). */
export type CardTopUpOptions = {
  available: boolean; needsKyc?: boolean; provider: string | null; currency: string | null; minimum: string | null;
  dailyLimitUsd: string | null; holdHours: number | null; feePercent: string | null;
};
export type CardTopUp = {
  reference: string; status: "pending" | "completed" | "failed" | "review" | "refunded" | "charged_back";
  amount: string; currency: string; credited: string | null; card: string | null; availableToSendAt: string | null;
  redirectUrl?: string; provider?: string;
};
export const cardTopUpOptions = () =>
  call<CardTopUpOptions>("GET", "/api/wallet/topup/card/options")
    .catch(() => ({ available: false, provider: null, currency: null, minimum: null, dailyLimitUsd: null,
                    holdHours: null, feePercent: null } as CardTopUpOptions));
export const startCardTopUp = (amount: string) => call<CardTopUp>("POST", "/api/wallet/topup/card", { amount });
export const cardTopUpStatus = (reference: string) =>
  call<CardTopUp>("GET", `/api/wallet/topup/card/${encodeURIComponent(reference)}`);
/** Sandbox only (non-production API): pretend the card page was paid or declined. */
export const simulateCardTopUp = (reference: string, status: "paid" | "failed") =>
  call<CardTopUp>("POST", `/api/dev/card-topup/${encodeURIComponent(reference)}`, { status });
