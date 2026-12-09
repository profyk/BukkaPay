"use client"

import type { ReactNode } from "react"
import { useEffect, useState } from "react"
import Link from "next/link"
import { usePathname } from "next/navigation"
import { ThemeToggle } from "@/components/theme-toggle"
import { type Env, SANDBOX_CODE, getEnv, getToken, sandboxAvailable, setEnv, signOut } from "@/lib/api"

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
    ? <span className="rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-800 dark:bg-amber-500/20 dark:text-amber-300">SANDBOX</span>
    : <span className="rounded-full bg-emerald-100 px-3 py-1 text-xs font-bold text-emerald-800 dark:bg-emerald-500/20 dark:text-emerald-300">PRODUCTION</span>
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
    <div className="flex rounded-full border border-line p-0.5 text-xs font-semibold dark:border-white/15" role="tablist" aria-label="Environment">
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

/** A strip on every sandbox page: test money only, and the fixed code. */
export function SandboxStrip() {
  const [env, setE] = useState<Env>("production")
  useEffect(() => setE(getEnv()), [])
  if (env !== "sandbox") return null
  return (
    <div className="bg-amber-400 px-4 py-1.5 text-center text-xs font-semibold text-amber-950" role="status">
      Sandbox — test keys and test money only. Email and SMS codes are {SANDBOX_CODE}.
    </div>
  )
}

export function TopBar({ children }: { children?: ReactNode }) {
  return (
    <header className="sticky top-0 z-20 border-b border-line bg-white/90 backdrop-blur dark:bg-[#0D0D1A]/90 dark:border-white/10">
      <SandboxStrip />
      <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
        <Link href="/orgs" className="flex items-center gap-2 font-display font-semibold">
          <img src="/icon.png" alt="" className="h-8 w-8 rounded-lg" />
          <span>BukkaPay <span className="text-brand-600 dark:text-brand-300">POS Developers</span></span>
        </Link>
        <div className="min-w-0 flex-1 truncate">{children}</div>
        <nav className="flex items-center gap-3">
          <Link href="/docs" className="text-sm font-medium text-ink-soft hover:underline dark:text-white/75">Docs</Link>
          <EnvSwitch />
          <ThemeToggle />
          <button onClick={() => signOut()} className="text-sm text-ink-muted hover:underline dark:text-white/60">Sign out</button>
        </nav>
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
      <div className="mx-auto grid max-w-6xl gap-6 px-4 py-6 md:grid-cols-[210px_1fr]">
        <nav className="flex flex-row gap-1 overflow-x-auto md:sticky md:top-24 md:max-h-[calc(100vh-7rem)] md:flex-col md:self-start md:overflow-y-auto" aria-label="Portal">
          {NAV.map((n) => {
            const href = base + n.href
            const on = n.href === "" ? pathname === base : pathname.startsWith(href)
            return <Link key={n.href} href={href} aria-current={on ? "page" : undefined}
              className={`whitespace-nowrap rounded-lg px-3 py-2 text-sm transition ${on ? "bg-brand-50 font-semibold text-brand-700 dark:bg-white/10 dark:text-white" : "text-ink-soft hover:bg-surface dark:text-white/70 dark:hover:bg-white/5"}`}>{n.label}</Link>
          })}
          <div className="mt-2"><EnvBadge /></div>
        </nav>
        <main className="min-w-0 space-y-6">{children}</main>
      </div>
    </div>
  )
}
