/** The only network calls the public pay app makes: anonymous, no tokens. */

export const API = process.env.NEXT_PUBLIC_API_URL || "https://api.bukkapay.com";
export const APP = process.env.NEXT_PUBLIC_APP_URL || "https://app.bukkapay.com";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isId = (v: string) => UUID.test(v);
export const isRef = (v: string) => /^[A-Z0-9-]{4,40}$/i.test(v);

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

/** One key per payment attempt: a double tap or retry replays the first request instead of paying twice. */
export const newAttemptKey = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;

export async function api<T>(method: "GET" | "POST", path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method === "POST") headers["Idempotency-Key"] = idempotencyKey || newAttemptKey();
  const res = await fetch(API + path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(data.error || data.detail?.[0]?.msg || "Something went wrong. Please try again.", res.status);
  return data as T;
}

export const money = (ccy: string, v: string | number | null | undefined) => {
  const n = Number(v || 0);
  try {
    return new Intl.NumberFormat("en-ZA", { style: "currency", currency: ccy, currencyDisplay: "narrowSymbol" }).format(n);
  } catch {
    return `${ccy} ${n.toFixed(2)}`;
  }
};

/** Only send the browser to addresses we expect (the bank or our own app). */
export function safeRedirect(url: string) {
  try {
    const u = new URL(url);
    // Allow-listed payment pages only: Stitch (South Africa), DPO Pay (Southern Africa card acquirer), BukkaPay.
    const ok = u.protocol === "https:" && (/(^|\.)stitch\.money$/.test(u.hostname) || /(^|\.)bukkapay\.com$/.test(u.hostname)
      || /(^|\.)3gdirectpay\.com$/.test(u.hostname) || /(^|\.)dpopay\.com$/.test(u.hostname));
    if (ok) window.location.assign(u.toString());
    else throw new Error("unexpected redirect");
  } catch {
    throw new ApiError("We couldn't open your bank's payment page. Please try again.", 502);
  }
}

export type PaymentLink = {
  id: string; amount: string; currency: string; description: string | null; amountPaid: string;
  remainingBalance: string | null; allowPartialPayment: boolean; minimumPayment: string | null; status: string;
  expiresAt: string | null; destination: string; businessName: string | null; businessLogo: string | null;
  senderName: string | null; createdAt: string;
  campaign?: Campaign | null;
  paynow?: { methods: { value: string; label: string }[]; test: boolean } | null;
  payerCountry?: string | null; receiveCurrency?: string | null; cardCheckout?: boolean; cardCheckoutMode?: string | null;
  invoice: { customerName: string; items: { description?: string; name?: string; quantity?: number; unitPrice?: string; price?: string; amount?: string }[];
             totalAmount: string; dueDate: string | null; notes: string | null } | null;
};

/** A contribution campaign (funeral, church, wedding…) paid through its payment link. */
export type Campaign = {
  id: string; title: string; description: string | null; type: string; typeLabel: string;
  beneficiaryNote: string | null; currency: string; raised: string | null; target: string | null;
  contributors: number; endsAt: string | null; open: boolean; suspended: boolean;
  organiser: { name: string; verified: boolean }; destination: string; feePercent: string; minimum: string;
  recent: { name: string; amount: string | null; at: string }[];
};
