import type { ReactNode } from "react"
import { ThemeToggle } from "@/components/theme-toggle"

const POINTS = [
  { t: "Merchant-presented dynamic QR", d: "Your POS asks for a payment and shows a one-time code; customers scan and approve in the BukkaPay app." },
  { t: "Sandbox first", d: "Test keys and a POS simulator against an isolated sandbox — no real money." },
  { t: "Signed webhooks", d: "HMAC-signed confirmations with retries, replay and a status API fallback." },
  { t: "Scoped credentials", d: "Keys that can only create, read or refund POS payments; rotate without downtime." },
]

/** Deep-blue brand panel + form, for the POS Developer Portal sign-in. */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <main className="min-h-screen grid lg:grid-cols-[1.05fr_1fr] bg-white dark:bg-[#0D0D1A]">
      <section className="relative overflow-hidden bg-[#010C38] px-6 py-10 text-white sm:px-10 lg:flex lg:flex-col lg:justify-between lg:p-14">
        <div aria-hidden className="pointer-events-none absolute -right-24 -top-32 h-96 w-96 rounded-full bg-[#0052FF]/40 blur-3xl" />
        <div aria-hidden className="pointer-events-none absolute -bottom-40 -left-24 h-96 w-96 rounded-full bg-cyan-400/15 blur-3xl" />

        <div className="relative flex items-center gap-3">
          <img src="/icon.png" alt="" className="h-10 w-10 rounded-xl shadow-lg shadow-black/30" />
          <p className="font-display text-lg font-semibold">BukkaPay <span className="text-cyan-300">POS Developers</span></p>
        </div>

        <div className="relative mt-10 lg:mt-0">
          <h1 className="font-display text-3xl font-semibold leading-tight sm:text-4xl xl:text-5xl">
            Put BukkaPay on every till.
          </h1>
          <ul className="mt-8 hidden gap-4 sm:grid">
            {POINTS.map((p) => (
              <li key={p.t} className="flex gap-3">
                <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-cyan-300" />
                <span><span className="font-semibold">{p.t}.</span> <span className="text-white/65">{p.d}</span></span>
              </li>
            ))}
          </ul>

          {/* Till preview */}
          <div className="mt-10 hidden max-w-sm rounded-2xl border border-white/10 bg-white/[0.06] p-5 backdrop-blur lg:block">
            <p className="text-[11px] font-semibold uppercase tracking-widest text-emerald-300">Payment received</p>
            <p className="mt-1 font-display text-3xl font-semibold">R 150.00</p>
            <p className="mt-1 text-sm text-white/55">from Thabo M. · Scan to pay · just now</p>
          </div>
        </div>

        <p className="relative mt-10 text-xs text-white/40 lg:mt-0">Funds are held and settled through BukkaPay's licensed partners in each country.</p>
      </section>

      <section className="relative flex items-center justify-center px-6 py-10 sm:px-10">
        <div className="absolute right-4 top-4"><ThemeToggle /></div>
        <div className="w-full max-w-md">{children}</div>
      </section>
    </main>
  )
}
