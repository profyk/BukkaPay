/** Autopays: scheduled payments to a BukkaPay person or business (PIN once at setup), or reminders for other bills. */
import { API_BASE } from "./config";
import { getAuthHeader } from "./auth";

async function call<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(API_BASE + path, {
    method,
    headers: { ...(body !== undefined ? { "Content-Type": "application/json" } : {}), ...(await getAuthHeader()) },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data as T;
}

export type AutopayRun = { dueDate: string; status: "pending" | "paid" | "retrying" | "failed" | "skipped" | "reminded"; attempts: number; amount: string; error?: string | null; paidAt?: string | null; nextAttemptAt?: string | null };
export type Autopay = {
  id: string; billName: string; amount: string; currency?: string | null; frequency: "weekly" | "monthly" | "yearly";
  status: "active" | "paused" | "cancelled" | "ended"; pausedReason?: string | null; nextDueDate?: string | null;
  payee: { type: "wallet" | "merchant" | "reminder"; label?: string | null; merchantId?: string | null };
  fromCardId?: string | null; startDate?: string | null; endDate?: string | null; maxPayments?: number | null;
  paymentsMade: number; remindDaysBefore: number; createdAt: string; runs?: AutopayRun[];
};
export type NewAutopay = {
  billName: string; amount: string; frequency: Autopay["frequency"]; startDate?: string; endDate?: string; maxPayments?: number;
  remindDaysBefore?: number; payee?: { type: "wallet"; to: string } | { type: "merchant"; merchantId: string };
  fromCardId?: string; pin?: string; payeeLabel?: string; currency?: string;
};

const P = "/api/autopays";
export const fetchAutopays = () => call<Autopay[]>("GET", P);
export const fetchAutopay = (id: string) => call<Autopay>("GET", `${P}/${encodeURIComponent(id)}`);
export const createAutopay = (body: NewAutopay) => call<Autopay>("POST", P, body);
export const editAutopay = (id: string, body: Partial<NewAutopay> & { pin?: string }) => call<Autopay>("PATCH", `${P}/${encodeURIComponent(id)}`, body);
export const autopayAction = (id: string, action: "pause" | "resume" | "skip" | "cancel") => call<Autopay>("POST", `${P}/${encodeURIComponent(id)}/${action}`);
