/**
 * Digital marketplace and subscriptions (server: app/commerce). Every rule — feature availability,
 * platform, wallet currency, PIN, mandate — is enforced by the API; the app only shows the result.
 * Amounts are shown with their ISO currency code so a USD price is never shown with a local symbol.
 */
import { API_BASE } from "./config";
import { getAuthHeader } from "./auth";
import { newIdempotencyKey } from "./api";

export type ApiError = Error & { status?: number; code?: string };

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(API_BASE + path, {
    method,
    headers: { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...(await getAuthHeader()) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err: ApiError = new Error(data.error || "Something went wrong. Please try again.");
    err.status = res.status;
    err.code = data.code;
    throw err;
  }
  return data as T;
}

export const money = (amount: string | number | null | undefined, currency: string) =>
  `${currency} ${Number(amount ?? 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export const everyLabel = (interval: string | null, count = 1) =>
  !interval || interval === "one_time" ? "one-time" : count === 1 ? `per ${interval}` : `every ${count} ${interval}s`;

export type ProductCard = {
  id: string; slug: string; name: string; tagline: string | null; logoUrl: string | null; type: "one_time" | "subscription";
  currency: string; featured: boolean; category: { slug: string; name: string } | null;
  seller: { id: string; name: string }; fromPrice: string | null; fromInterval: string | null;
  rating: number | null; reviews: number;
};
export type Category = { id: string; slug: string; name: string; description: string | null; icon: string | null; products: number };
export type Plan = {
  id: string; name: string; description: string | null; price: string; currency: string; interval: string;
  intervalCount: number; every: string | null; trialDays: number; features: string[]; active: boolean;
};
export type ProductDetail = ProductCard & {
  description: string; images: string[]; deliveryMethod: string; termsUrl: string | null; refundDays: number;
  refundPolicy: string; plans: Plan[];
  seller: { id: string; name: string; about: string | null; website: string | null; supportEmail: string; logoUrl: string | null };
  reviewList: { rating: number; comment: string | null; by: string; at: string }[];
  checkout: { available: boolean; status: string; message: string | null };
};
export type CheckoutPreview = {
  plan: Plan; product: { id: string; name: string; logoUrl: string | null };
  merchant: { name: string; supportEmail: string; website: string | null; legalName: string };
  currency: string; price: string; fees: string; taxes: string; totalToday: string; recurring: boolean;
  every: string | null; trialDays: number; refundPolicy: string; refundDays: number; termsUrl: string | null;
  wallets: { id: string; currency: string; balance: string; type: string }[]; mandate: string | null;
  canPay: boolean; reason: string | null;
};
export type Order = {
  id: string; reference: string; kind: string; status: string; currency: string; amount: string;
  product: { id: string; name: string | null; logoUrl: string | null }; plan: Plan | null;
  fulfilmentStatus: string; delivery?: string | null; createdAt: string; refundedAt: string | null; refundedAmount?: string;
  subscriptionId: string | null; refundPolicy: string | null;
  refundRequest?: { id: string; status: "open" | "approved" | "declined" | "escalated" | "cancelled"; amount: string;
                    reason: string; response: string | null; createdAt: string | null } | null;
};
export type Subscription = {
  id: string; status: string; productId: string; productName: string | null; logoUrl: string | null; planId: string;
  planName: string | null; merchantName: string | null; currency: string; amount: string; interval: string;
  intervalCount: number; every: string; walletId: string; currentPeriodEnd: string; nextBillingAt: string | null;
  trialEnd: string | null; cancelAtPeriodEnd: boolean; cancelledAt: string | null; graceUntil: string | null;
  pendingPlanId: string | null;
};
export type SubscriptionDetail = Subscription & {
  invoices: { id: string; number: string; status: string; amount: string; currency: string; periodStart: string; periodEnd: string; paidAt: string | null; attempts: number }[];
  events: { type: string; actor: string; at: string }[];
  plans: Plan[];
  mandate: { wording: string; acceptedAt: string; revokedAt: string | null } | null;
};

export const marketHome = () =>
  call<{ categories: Category[]; featured: ProductCard[]; popular: ProductCard[]; newest: ProductCard[] }>("GET", "/api/marketplace/home");
export const searchProducts = (params: { q?: string; category?: string; sort?: string; page?: number }) => {
  const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]));
  return call<{ items: ProductCard[]; total: number; page: number; pages: number }>("GET", `/api/marketplace/products?${qs}`);
};
export const productDetail = (idOrSlug: string) => call<ProductDetail>("GET", `/api/marketplace/products/${encodeURIComponent(idOrSlug)}`);
export const checkoutPreview = (planId: string, walletId?: string) =>
  call<CheckoutPreview>("GET", `/api/marketplace/plans/${planId}/checkout${walletId ? `?walletId=${walletId}` : ""}`);
export const checkout = (body: { planId: string; walletId: string; pin: string; acceptTerms: boolean; acceptMandate: boolean },
                         idempotencyKey = newIdempotencyKey()) =>
  call<{ order: Order | null; subscription: Subscription | null; replayed: boolean }>("POST", "/api/marketplace/checkout",
    { ...body, idempotencyKey });
export const myOrders = () => call<Order[]>("GET", "/api/marketplace/orders");
/** Withdraw an open (or escalated) refund request. */
export const cancelRefundRequest = (requestId: string) =>
  call<{ id: string; status: string }>("POST", `/api/marketplace/refund-requests/${requestId}/cancel`);
export const requestRefund = (orderId: string, reason: string, amount?: string) =>
  call<{ id: string; status: string }>("POST", `/api/marketplace/orders/${orderId}/refund-request`, { reason, amount: amount || undefined });
export const myOrder = (id: string) => call<Order>("GET", `/api/marketplace/orders/${id}`);
export const reviewProduct = (productId: string, rating: number, comment?: string) =>
  call("POST", `/api/marketplace/products/${productId}/reviews`, { rating, comment });

export const mySubscriptions = () => call<Subscription[]>("GET", "/api/subscriptions");
export const subscriptionDetail = (id: string) => call<SubscriptionDetail>("GET", `/api/subscriptions/${id}`);
export const cancelSubscription = (id: string) => call<Subscription>("POST", `/api/subscriptions/${id}/cancel`, {});
export const retrySubscription = (id: string) => call<{ outcome: string; subscription: Subscription }>("POST", `/api/subscriptions/${id}/retry`, {});
export const changeSubscriptionPlan = (id: string, planId: string) =>
  call<Subscription>("POST", `/api/subscriptions/${id}/change-plan`, { planId, acceptMandate: true });
