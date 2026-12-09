/** Cloudflare Turnstile "human check" for sign-in / sign-up / forgot-password. The site key is public. */
export const TURNSTILE_SITE_KEY = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY || "0x4AAAAAAGniuvTx_2IJ5OJX"
export const HUMAN_CHECKED = /^\/auth\/(login|signup|forgot-password)$/

declare global {
  interface Window {
    turnstile?: {
      render: (el: HTMLElement, opts: Record<string, unknown>) => string
      reset: (id?: string) => void
      remove: (id: string) => void
    }
  }
}

let current: string | null = null
let widget: string | null = null

export function setWidget(id: string | null) { widget = id }
export function setHumanToken(t: string | null) { current = t }
/** One-time token for the next protected request; the widget fetches a fresh one straight away. */
export function takeHumanToken(): string | null {
  const t = current
  current = null
  if (t && widget && typeof window !== "undefined") window.turnstile?.reset(widget)
  return t
}

/** The widget only works on the hostnames registered with Cloudflare (bukkapay.com and its subdomains) — exactly where
 *  the server asks for it. Local development, CI and Vercel previews skip it (Cloudflare would answer 400 there). */
export function humanCheckEnabled(): boolean {
  if (typeof window === "undefined") return false
  const h = window.location.hostname
  return h === "bukkapay.com" || h.endsWith(".bukkapay.com")
}

let loading: Promise<void> | null = null
export function loadTurnstile(): Promise<void> {
  if (typeof window === "undefined") return Promise.resolve()
  if (window.turnstile) return Promise.resolve()
  loading ??= new Promise((ok, bad) => {
    const s = document.createElement("script")
    s.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
    s.async = true
    s.onload = () => ok()
    s.onerror = () => { loading = null; bad(new Error("security check unavailable")) }
    document.head.appendChild(s)
  })
  return loading
}
