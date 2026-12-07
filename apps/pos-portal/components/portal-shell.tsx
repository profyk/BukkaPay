"use client"

import type { ReactNode } from "react"
import { useEffect, useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { type Env, getEnv, getToken, sandboxAvailable, setEnv, signOut } from "@/lib/api"

const NAV = [
  { href: "", label: "Overview" },
  { href: "/credentials", label: "Credentials" },
  { href: "/webhooks", label: "Webhooks" },
  { href: "/activity", label: "Activity" },
  { href: "/simulator", label: "POS simulator" },
  { href: "/stores", label: "Stores & tills" },
  { href: "/team", label: "Team" },
]

export function EnvBadge() {
  const [env, setE] = useState<Env>("production")
  useEffect(() => setE(getEnv()), [])
  return env === "sandbox"
    ? <span className="rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-800">SANDBOX</span>
    : <span className="rounded-full bg-emerald-100 px-3 py-1 text-xs font-bold text-emerald-800">PRODUCTION</span>
}

export function EnvSwitch() {
  const [env, setE] = useState<Env>("production")
  useEffect(() => setE(getEnv()), [])
  const change = (next: Env) => {
    setEnv(next)
    // Each environment has its own accounts: sign in again if this one has no session.
    window.location.href = getToken(next) ? "/orgs" : "/login"
  }
  return (
    <div className="flex rounded-full border border-line p-0.5 text-xs font-semibold" role="tablist" aria-label="Environment">
      {(["production", "sandbox"] as Env[]).map((e) => (
        <button key={e} role="tab" aria-selected={env === e} disabled={e === "sandbox" && !sandboxAvailable()}
          title={e === "sandbox" && !sandboxAvailable() ? "The sandbox isn't deployed yet" : undefined}
          onClick={() => env !== e && change(e)}
          className={`rounded-full px-3 py-1 ${env === e ? (e === "sandbox" ? "bg-amber-500 text-white" : "bg-emerald-600 text-white") : "text-ink-muted disabled:opacity-40"}`}>
          {e === "production" ? "Production" : "Sandbox"}
        </button>))}
    </div>
  )
}

export function TopBar({ children }: { children?: ReactNode }) {
  return (
    <header className="sticky top-0 z-10 border-b border-line bg-white/90 backdrop-blur dark:bg-[#0D0D1A]/90 dark:border-white/10">
      <div className="mx-auto flex max-w-6xl items-center gap-4 px-4 py-3">
        <Link href="/orgs" className="flex items-center gap-2 font-display font-semibold">
          <img src="/icon.png" alt="" className="h-8 w-8 rounded-lg" /> BukkaPay <span className="text-brand-600">POS Developers</span>
        </Link>
        <div className="flex-1">{children}</div>
        <Link href="/docs" className="text-sm font-medium text-ink-soft hover:underline">Docs</Link>
        <EnvSwitch />
        <button onClick={() => signOut()} className="text-sm text-ink-muted hover:underline">Sign out</button>
      </div>
    </header>
  )
}

export function OrgShell({ id, name, children }: { id: string; name?: string; children: ReactNode }) {
  const pathname = usePathname()
  const base = `/o/${id}`
  return (
    <div className="min-h-screen">
      <TopBar><span className="text-sm font-semibold">{name}</span></TopBar>
      <div className="mx-auto grid max-w-6xl gap-6 px-4 py-6 md:grid-cols-[200px_1fr]">
        <nav className="flex flex-row flex-wrap gap-1 md:flex-col" aria-label="Portal">
          {NAV.map((n) => {
            const href = base + n.href
            const on = n.href === "" ? pathname === base : pathname.startsWith(href)
            return <Link key={n.href} href={href} className={`rounded-lg px-3 py-2 text-sm ${on ? "bg-brand-50 font-semibold text-brand-700 dark:bg-white/10 dark:text-white" : "text-ink-soft hover:bg-surface dark:text-white/70"}`}>{n.label}</Link>
          })}
          <div className="mt-2"><EnvBadge /></div>
        </nav>
        <main className="min-w-0 space-y-6">{children}</main>
      </div>
    </div>
  )
}
