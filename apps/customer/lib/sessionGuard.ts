/**
 * Signs the customer out when the API says their session is no longer valid.
 *
 * Without this, an expired or revoked session left every screen showing
 * "Unauthorized", empty balances and "no ZAR wallet" instead of the sign-in
 * screen. The API answers exactly `{"error": "Unauthorized"}` (401) for a
 * missing/expired session; other 401s — a wrong PIN ("Incorrect PIN…"), a
 * wrong password on sign-in — carry their own message and are left alone.
 */
import { router } from "expo-router";
import { API_BASE } from "./config";
import { clearAuthToken } from "./auth";

let installed = false;
let signingOut = false;

function hasAuthHeader(init?: RequestInit): boolean {
  const h = init?.headers as any;
  if (!h) return false;
  if (typeof h.get === "function") return !!h.get("Authorization");
  if (Array.isArray(h)) return h.some(([k]: [string]) => k.toLowerCase() === "authorization");
  return Object.keys(h).some((k) => k.toLowerCase() === "authorization");
}

export function installSessionGuard(): void {
  if (installed || typeof globalThis.fetch !== "function") return;
  installed = true;
  const original = globalThis.fetch.bind(globalThis);
  globalThis.fetch = async (input: any, init?: RequestInit) => {
    const res = await original(input, init);
    const url = typeof input === "string" ? input : input?.url ?? String(input);
    if (res.status === 401 && !signingOut && url.startsWith(API_BASE) && hasAuthHeader(init) && !url.includes("/api/auth/logout")) {
      const body = await res.clone().json().catch(() => null);
      if (body?.error === "Unauthorized") {
        signingOut = true;
        try {
          await clearAuthToken();
          router.replace("/(auth)/login" as any);
        } catch {
          // Router not mounted yet: the auth gate on the next screen sends them to sign in.
        } finally {
          setTimeout(() => { signingOut = false; }, 2000);
        }
      }
    }
    return res;
  };
}
