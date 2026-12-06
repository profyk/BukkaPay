/**
 * Test setup through the REAL API (same endpoints the apps use). Each test creates its own users with unique
 * e-mails and phone numbers, so runs are isolated and repeatable; the whole `bukkapay_e2e` database is rebuilt
 * at the start of every run by backend/scripts/e2e_server.py.
 */
import { randomInt, randomUUID } from "node:crypto";

import { ADMIN_MASTER_KEY, URLS } from "../../../env.mjs";
import { clearRateLimits } from "./redis";

export const PASSWORD = "E2e-pass-1234";
export const PIN = "135791";

type Json = Record<string, any>;

export async function api<T = any>(method: string, path: string, body?: unknown, token?: string,
                                   headers: Record<string, string> = {}): Promise<{ status: number; data: T }> {
  const res = await fetch(`${URLS.api}${path}`, {
    method,
    headers: {
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(method !== "GET" ? { "Idempotency-Key": randomUUID() } : {}),
      ...headers,
    },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  return { status: res.status, data: (text ? JSON.parse(text) : null) as T };
}

export async function ok<T = any>(method: string, path: string, body?: unknown, token?: string,
                                  headers?: Record<string, string>): Promise<T> {
  const r = await api<T>(method, path, body, token, headers);
  if (r.status >= 300) throw new Error(`${method} ${path} → ${r.status}: ${JSON.stringify(r.data)}`);
  return r.data;
}

export const uniqueEmail = (tag: string) => `e2e.${tag}.${Date.now()}.${randomInt(1e6)}@e2e.test`;
export const uniqueUsername = (tag: string) => `e2e_${tag}_${randomInt(1e9)}`.slice(0, 30);
const digits = (n: number) => Array.from({ length: n }, () => randomInt(10)).join("");
/** Valid, unique mobile numbers (backend/app/governance/onboarding.py rules). */
export const uniquePhone = (country: "ZA" | "ZW") => (country === "ZA" ? `+278${digits(8)}` : `+26377${digits(7)}`);

/** The 6-digit e-mail code the (fake) Supabase "sent". */
export async function emailCode(email: string): Promise<string> {
  for (let i = 0; i < 20; i++) {
    const r = await fetch(`${URLS.fake}/__e2e/otp?email=${encodeURIComponent(email)}`);
    if (r.ok) return (await r.json()).code;
    await new Promise((res) => setTimeout(res, 250));
  }
  throw new Error(`no e-mail code was sent to ${email}`);
}

export type Account = { token: string; email: string; user: Json };

/** A confirmed customer (or business) account with a transaction PIN. */
export async function createAccount(country: "ZA" | "ZW", opts: { business?: boolean; name?: string } = {}): Promise<Account> {
  await clearRateLimits();  // setup traffic, not what's under test
  const email = uniqueEmail(country.toLowerCase());
  await ok("POST", "/api/auth/signup", {
    name: opts.name ?? "E2E Tester", email, username: uniqueUsername(country.toLowerCase()), password: PASSWORD,
    phone: uniquePhone(country), residenceCountry: country, acceptTerms: true,
    ...(opts.business ? { app: "merchant" } : {}),
  });
  const verified = await ok<{ token: string; user: Json }>("POST", "/api/auth/otp/verify", {
    email, code: await emailCode(email), ...(opts.business ? { app: "merchant" } : {}),
  });
  await ok("POST", "/api/auth/pin", { newPin: PIN }, verified.token);
  return { token: verified.token, email, user: verified.user };
}

/**
 * Admin calls in E2E use the master key, which exists only in the E2E API's environment. Outside production it
 * carries every admin permission (in production the API limits it to the owner's recovery invite). Admin
 * sign-in itself isn't exercised here: the super admin can only be the platform owner's address.
 */
export const adminHeaders = () => ({ "x-admin-token": ADMIN_MASTER_KEY });

export const firstWallet = async (token: string) => (await ok<Json[]>("GET", "/api/cards", undefined, token))[0];
