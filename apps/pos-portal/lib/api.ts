"use client"

/** API client for the POS Developer Portal. Two environments, each a separate BukkaPay deployment with its own
 *  accounts and data: Production (api.bukkapay.com) and Sandbox (NEXT_PUBLIC_SANDBOX_API_URL — test keys, test
 *  money only). The session token is kept per environment. Every rule (roles, scopes, approval) is enforced by the
 *  API; this app only presents it. */

export type Env = "production" | "sandbox"
const URLS: Record<Env, string> = {
  production: (process.env.NEXT_PUBLIC_API_URL ?? "https://api.bukkapay.com").replace(/\/$/, ""),
  sandbox: (process.env.NEXT_PUBLIC_SANDBOX_API_URL ?? "").replace(/\/$/, ""),
}
const ENV_KEY = "bukkapay_pos_portal_env"

export const sandboxAvailable = () => !!URLS.sandbox

/** The sandbox build of the BukkaPay app, where a test customer pays a sandbox QR. */
export const SANDBOX_APP_URL = (process.env.NEXT_PUBLIC_SANDBOX_APP_URL ?? "https://sandbox.bukkapay.com").replace(/\/$/, "")
/** One-time codes in the sandbox (no email or SMS is sent there). */
export const SANDBOX_CODE = "000000"

export function getEnv(): Env {
  if (typeof window === "undefined") return "production"
  try { return window.localStorage.getItem(ENV_KEY) === "sandbox" && sandboxAvailable() ? "sandbox" : "production" } catch { return "production" }
}

export function setEnv(env: Env) {
  try { window.localStorage.setItem(ENV_KEY, env) } catch { /* storage unavailable */ }
}

export function apiUrl(env: Env = getEnv()): string { return URLS[env] }

const tokenKey = (env: Env) => `bukkapay_pos_portal_token_${env}`

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) { super(message); this.status = status }
}

export function getToken(env: Env = getEnv()): string | null {
  if (typeof window === "undefined") return null
  try { return window.localStorage.getItem(tokenKey(env)) } catch { return null }
}

export function setToken(token: string | null, env: Env = getEnv()) {
  try {
    if (token) window.localStorage.setItem(tokenKey(env), token)
    else window.localStorage.removeItem(tokenKey(env))
  } catch { /* storage unavailable */ }
}

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown; apiKey?: string } = {}): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) }
  const token = init.apiKey ?? getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  let body = init.body
  if (init.json !== undefined) {
    headers["Content-Type"] = "application/json"
    body = JSON.stringify(init.json)
  }
  const method = (init.method ?? "GET").toUpperCase()
  if (method !== "GET" && !Object.keys(headers).some((k) => k.toLowerCase() === "idempotency-key")) {
    headers["Idempotency-Key"] = idempotencyKey()
  }
  const base = apiUrl()
  if (!base) throw new ApiError("The sandbox isn't configured for this portal yet.", 503)
  const res = await fetch(`${base}/api/v1${path}`, { ...init, headers, body })
  if (res.status === 401 && !init.apiKey && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    setToken(null)
    window.location.href = "/login"
  }
  const text = await res.text()
  const data = text ? safeJson(text) : null
  if (!res.ok) {
    const message = (data && (data.error || data.message || data.detail?.[0]?.msg)) || `Request failed (${res.status})`
    throw new ApiError(message, res.status)
  }
  return data as T
}

function safeJson(text: string) { try { return JSON.parse(text) } catch { return text } }

export function idempotencyKey() {
  return `pos-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

export async function signOut() {
  const token = getToken()
  if (token) {
    try { await fetch(`${apiUrl()}/api/v1/auth/logout`, { method: "POST", headers: { Authorization: `Bearer ${token}` } }) } catch { /* expires anyway */ }
  }
  setToken(null)
  window.location.replace("/login")
}
