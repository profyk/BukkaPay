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


const NAV: { href: string; label: string; cap?: "collect" | "finance" | "settings" | "developer" | "owner" }[] = [
  { href: "", label: "Overview" },
  { href: "/insights", label: "Insights" },
  { href: "/customers", label: "Customers" },
  { href: "/transactions", label: "Transactions" },
  { href: "/qr", label: "QR codes", cap: "collect" },
  { href: "/pos", label: "POS Connect", cap: "collect" },
  { href: "/links", label: "Checkout links", cap: "collect" },
  { href: "/trade", label: "Trade invoices", cap: "collect" },
  { href: "/marketplace", label: "Marketplace" },
  { href: "/agent", label: "Cash agent" },
  { href: "/billing", label: "Bills", cap: "owner" },
  { href: "/plan", label: "Plan & billing", cap: "finance" },
  { href: "/settlements", label: "Settlements", cap: "finance" },
  { href: "/global-payouts", label: "Global payouts", cap: "finance" },
  { href: "/bulk-payouts", label: "Bulk payouts", cap: "finance" },
  { href: "/staff", label: "Staff", cap: "settings" },
  { href: "/developers", label: "Developers", cap: "developer" },
  { href: "/verification", label: "Verification" },
  { href: "/settings", label: "Settings" },
  { href: "/support", label: "Help & support" },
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
        <aside className="no-print lg:w-60 lg:min-h-screen border-b lg:border-b-0 lg:border-r border-line bg-white dark:bg-white/[0.02] dark:border-white/10">
          <div className="p-4 lg:p-5">
            <Link href="/businesses" className="text-xs text-ink-muted hover:text-brand-600">← All businesses</Link>
            <p className="mt-2 font-display text-lg font-semibold leading-tight">{merchant?.businessName ?? "…"}</p>
            {merchant && <p className="text-xs text-ink-muted capitalize">{merchant.role} · {merchant.currency}</p>}
          </div>
          <nav className="flex lg:flex-col gap-1 overflow-x-auto px-3 pb-3 lg:pb-0">
            {NAV.filter((n) => !n.cap || can(merchant?.role, n.cap)).map((n) => {
              const href = base + n.href
              const active = n.href === "" ? pathname === base : pathname.startsWith(href)
              return (
                <Link key={n.href} href={href}
                      className={`whitespace-nowrap rounded-xl px-3 py-2 text-sm font-medium transition ${active ? "bg-brand-600 text-white" : "text-ink-soft hover:bg-surface dark:text-white/70 dark:hover:bg-white/5"}`}>
                  {n.label}
                </Link>
              )
            })}
          </nav>
          {/* Phones: theme and sign-out stay reachable (the sidebar is a scroll strip there). */}
          <div className="lg:hidden flex items-center justify-between gap-3 px-4 pb-3">
            <ThemeToggle />
            <TillSoundToggle />
            <button className="text-xs font-semibold text-ink-muted hover:text-red-600" onClick={() => void signOut()}>Sign out</button>
          </div>
          <div className="hidden lg:flex lg:flex-col lg:items-start p-4 mt-auto gap-3">
            <ThemeToggle />
            <TillSoundToggle />
            <button className="text-xs text-ink-muted hover:text-red-600" onClick={() => void signOut()}>Sign out</button>
          </div>
        </aside>
        <main className="flex-1 px-4 py-6 sm:px-8 sm:py-8 max-w-6xl">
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
