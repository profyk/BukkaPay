/** Ratings & feedback: the server decides when it's a good moment to ask (after something went right, rarely). */
import { Platform } from "react-native";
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

export type FeedbackKind = "rating" | "nps" | "idea" | "bug" | "praise" | "complaint";
export type MyFeedback = { id: string; kind: FeedbackKind; rating: number | null; nps: number | null; message: string | null; status: string; reply: string | null; createdAt: string };
export type Trigger = "after_payment" | "after_topup" | "after_payout" | "after_escrow_release" | "after_autopay" | "after_withdrawal" | "manual";

export const shouldPrompt = (trigger: Trigger) => call<{ prompt: boolean; reason?: string }>("GET", `/api/feedback/prompt?trigger=${trigger}`);
export const dismissPrompt = () => call("POST", "/api/feedback/prompt/dismiss");
export const sendFeedback = (body: { kind?: FeedbackKind; rating?: number; nps?: number; message?: string; context?: Record<string, string> }) =>
  call<{ id: string; storeReview?: boolean; thanks: string }>("POST", "/api/feedback", {
    ...body, source: "customer_app", context: { platform: Platform.OS, ...(body.context ?? {}) },
  });
export const myFeedback = () => call<MyFeedback[]>("GET", "/api/feedback/mine");

export const STORE_URL = Platform.select({
  android: "market://details?id=com.bukkapay.app",
  ios: "itms-apps://apps.apple.com/app/bukkapay/id", // App Store id is added once the app is published there
  default: undefined,
});

// A tiny event bus: any screen can ask; the single <RatePrompt /> in the root layout answers.
type Listener = (trigger: Trigger) => void;
const listeners = new Set<Listener>();
export function onRatingRequest(l: Listener): () => void { listeners.add(l); return () => { listeners.delete(l); }; }
/** Call after something went right. Never blocks or throws; the server says if now is a good moment. */
export function askForRating(trigger: Trigger): void { setTimeout(() => listeners.forEach((l) => l(trigger)), 1200); }
