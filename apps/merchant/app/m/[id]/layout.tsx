"use client"

import Link from "next/link"
import { useParams, usePathname, useRouter } from "next/navigation"
import { useEffect, useState, type ReactNode } from "react"
import { getToken, signOut } from "@/lib/api"
import { can, useData, type Membership } from "@/lib/hooks"
import { Badge, Notice } from "@/components/ui"
import { MerchantContext, MerchantReloadContext } from "@/components/merchant-context"
import { PaymentAlert, TillSoundToggle } from "@/components/payment-alert"
import { ThemeToggle } from "@/components/theme-toggle"
import { FeedbackButton } from "@/components/feedback-button"


type Cap = "collect" | "finance" | "settings" | "developer" | "owner"
type NavItem = { href: string; label: string; cap?: Cap }
const NAV: { group: string; items: NavItem[] }[] = [
  { group: "Sell", items: [
    { href: "", label: "Overview" },
    { href: "/insights", label: "Insights" },
    { href: "/money-health", label: "Money health", cap: "finance" },
    { href: "/customers", label: "Customers" },
    { href: "/transactions", label: "Transactions" },
  ] },
  { group: "Get paid", items: [
    { href: "/qr", label: "QR codes", cap: "collect" },
    { href: "/pos", label: "POS Connect", cap: "collect" },
    { href: "/links", label: "Checkout links", cap: "collect" },
    { href: "/trade", label: "Trade invoices", cap: "collect" },
    { href: "/marketplace", label: "Marketplace" },
    { href: "/agent", label: "Cash agent" },
  ] },
  { group: "Money", items: [
    { href: "/settlements", label: "Settlements", cap: "finance" },
    { href: "/global-payouts", label: "Global payouts", cap: "finance" },
    { href: "/bulk-payouts", label: "Bulk payouts", cap: "finance" },
    { href: "/billing", label: "Bills", cap: "owner" },
    { href: "/plan", label: "Plan & billing", cap: "finance" },
  ] },
  { group: "Business", items: [
    { href: "/staff", label: "Staff", cap: "settings" },
    { href: "/developers", label: "Developers", cap: "developer" },
    { href: "/verification", label: "Verification" },
    { href: "/settings", label: "Settings" },
    { href: "/support", label: "Help & support" },
  ] },
]

export default function MerchantLayout({ children }: { children: ReactNode }) {
  const { id } = useParams<{ id: string }>()
  const pathname = usePathname()
  const router = useRouter()
  const [ready, setReady] = useState(false)
  const { data, error, reload } = useData<Membership[]>(ready ? "/merchant-memberships" : null)

  useEffect(() => {
    if (!getToken()) router.replace("/login")
    else setReady(true)
  }, [router])

  const merchant = data?.find((m) => m.id === id) ?? null
  const base = `/m/${id}`

  return (
    <MerchantContext.Provider value={merchant}>
    <MerchantReloadContext.Provider value={reload}>
      <div className="min-h-screen lg:flex">
        {/* Desktop: the sidebar is its own scroll area, pinned to the viewport; pages scroll on their own. */}
        <aside className="no-print lg:w-64 lg:shrink-0 lg:sticky lg:top-0 lg:h-screen lg:flex lg:flex-col border-b lg:border-b-0 lg:border-r border-line bg-white dark:bg-[#0b0b14] dark:border-white/10">
          <div className="p-4 lg:p-5">
            <Link href="/businesses" className="text-xs text-ink-muted hover:text-brand-600">← All businesses</Link>
            <p className="mt-2 font-display text-lg font-semibold leading-tight">{merchant?.businessName ?? "…"}</p>
            {merchant && <p className="text-xs text-ink-muted capitalize">{merchant.role} · {merchant.currency}</p>}
          </div>
          <nav aria-label="Business sections"
               className="flex lg:flex-col gap-1 overflow-x-auto lg:overflow-x-visible lg:overflow-y-auto lg:flex-1 lg:min-h-0 px-3 pb-3 lg:pb-4 [scrollbar-width:thin]">
            {NAV.map(({ group, items }) => {
              const visible = items.filter((n) => !n.cap || can(merchant?.role, n.cap))
              if (!visible.length) return null
              return (
                <div key={group} className="flex lg:flex-col gap-1 lg:mb-3">
                  <p className="hidden lg:block px-3 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted dark:text-white/40">{group}</p>
                  {visible.map((n) => {
                    const href = base + n.href
                    const active = n.href === "" ? pathname === base : pathname.startsWith(href)
                    return (
                      <Link key={n.href} href={href} aria-current={active ? "page" : undefined}
                            className={`whitespace-nowrap rounded-xl px-3 py-2 text-sm font-medium transition ${active ? "bg-brand-600 text-white shadow-sm" : "text-ink-soft hover:bg-surface dark:text-white/70 dark:hover:bg-white/5"}`}>
                        {n.label}
                      </Link>
                    )
                  })}
                </div>
              )
            })}
          </nav>
          {/* Phones: theme and sign-out stay reachable (the sidebar is a scroll strip there). */}
          <div className="lg:hidden flex items-center justify-between gap-3 px-4 pb-3">
            <ThemeToggle />
            <TillSoundToggle />
            <button className="text-xs font-semibold text-ink-muted hover:text-red-600" onClick={() => void signOut()}>Sign out</button>
          </div>
          <div className="hidden lg:flex lg:flex-col lg:items-start p-4 gap-3 border-t border-line dark:border-white/10">
            <ThemeToggle />
            <TillSoundToggle />
            {id && <FeedbackButton merchantId={String(id)} />}
            <button className="text-xs text-ink-muted hover:text-red-600" onClick={() => void signOut()}>Sign out</button>
          </div>
        </aside>
        <main className="flex-1 min-w-0 px-4 py-6 sm:px-8 sm:py-8 max-w-6xl">
          {error && <Notice tone="error">{error}</Notice>}
          {data && !merchant && <Notice tone="error">You don't have access to this business.</Notice>}
          {merchant && merchant.kybStatus !== "approved" && !pathname.endsWith("/verification") && (
            <div className="mb-6 no-print">
              <Notice tone="warn">
                <span className="font-semibold">Payments are switched off.</span>{" "}
                Verification status: <Badge value={merchant.kybStatus} />{" "}
                <Link className="underline font-semibold" href={`${base}/verification`}>Complete verification</Link>
              </Notice>
            </div>
          )}
          {merchant && children}
        </main>
        {merchant && <PaymentAlert merchantId={merchant.id} currency={(merchant as any).currency ?? (merchant as any).settlementCurrency} />}
      </div>
    </MerchantReloadContext.Provider>
    </MerchantContext.Provider>
  )
}
