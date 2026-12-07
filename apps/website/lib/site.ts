export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL ?? "https://www.bukkapay.com").replace(/\/$/, "")
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "https://api.bukkapay.com").replace(/\/$/, "")
export const MERCHANT_URL = process.env.NEXT_PUBLIC_MERCHANT_URL ?? "https://merchant.bukkapay.com"
export const APP_URL = process.env.NEXT_PUBLIC_APP_URL ?? "https://app.bukkapay.com"

export const NAV = [
  { href: "/marketplace", label: "Marketplace" },
  { href: "/wallet", label: "Wallet" },
  { href: "/subscriptions", label: "Subscriptions" },
  { href: "/cross-border", label: "Global payments" },
  { href: "/merchants", label: "For businesses" },
  { href: "/pos-connect", label: "Pay at the till" },
  { href: "/trade", label: "Trade" },
  { href: "/developers", label: "Developers" },
  { href: "/pricing", label: "Pricing" },
]

export const PAGES = [
  "", "/about", "/how-it-works", "/marketplace", "/subscriptions", "/developers", "/wallet", "/merchants", "/pos-connect", "/trade", "/travel", "/cross-border", "/payment-links", "/contributions",
  "/countries", "/pricing", "/partners", "/security", "/faq", "/contact", "/delete-account",
  "/legal",
]

export type PublicCountry = { code: string; name: string; region: string; status: "planned" | "pilot" | "live" | "suspended"; currency: string }

/** Country availability straight from the admin-controlled configuration.
 *  Revalidated hourly; if the API is unreachable we show nothing rather than
 *  guessing at availability. */
export async function getCountries(): Promise<PublicCountry[] | null> {
  try {
    const res = await fetch(`${API_URL}/api/v1/public/countries`, { next: { revalidate: 3600 } })
    if (!res.ok) return null
    return (await res.json()) as PublicCountry[]
  } catch {
    return null
  }
}
