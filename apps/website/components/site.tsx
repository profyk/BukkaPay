import Image from "next/image"
import Link from "next/link"
import type { ReactNode } from "react"
import type { Site } from "@/lib/content"
import { APP_URL, MERCHANT_URL, NAV } from "@/lib/site"

export function Logo({ dark = false }: { dark?: boolean }) {
  return (
    <Link href="/" className={`flex items-center gap-2.5 font-display text-xl font-bold tracking-tight ${dark ? "text-white" : "text-ink"}`} aria-label="BukkaPay home">
      <Image src="/logo.png" alt="BukkaPay logo" width={40} height={40} className="h-10 w-10 rounded-full shadow-sm" priority />
      BukkaPay
    </Link>
  )
}

export function AnnouncementBar({ settings }: { settings: Site["settings"] }) {
  const a = settings.announcement
  if (!a.enabled || !a.text) return null
  const tone = { info: "bg-brand-700 text-white", success: "bg-emerald-700 text-white", warning: "bg-amber-400 text-ink" }[a.tone]
  return (
    <div className={`${tone} text-center text-sm`}>
      <p className="mx-auto max-w-6xl px-4 py-2">
        {a.text}{" "}
        {a.link && <a href={a.link.href} className="font-semibold underline underline-offset-2">{a.link.label}</a>}
      </p>
    </div>
  )
}

export function Header({ settings }: { settings: Site["settings"] }) {
  return (
    <header className="sticky top-0 z-40 border-b border-line/60 bg-white/80 backdrop-blur-xl supports-[backdrop-filter]:bg-white/70">
      <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4">
        <Logo />
        <nav aria-label="Main" className="hidden lg:flex items-center gap-1 text-sm font-medium text-ink-soft">
          {NAV.map((n) => (
            <Link key={n.href} href={n.href} className="rounded-full px-3 py-2 transition-colors hover:bg-brand-50 hover:text-brand-700">{n.label}</Link>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <a href={MERCHANT_URL} className="hidden sm:inline-flex h-10 items-center rounded-full px-4 text-sm font-semibold text-ink transition-colors hover:bg-surface">Merchant web</a>
          <a href={`${APP_URL}/login`} className="hidden md:inline-flex h-10 items-center rounded-full px-4 text-sm font-semibold text-ink transition-colors hover:bg-surface">Log in</a>
          <a href={`${APP_URL}/signup`} className="inline-flex h-10 items-center whitespace-nowrap rounded-full bg-night px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-brand-700 sm:px-5">Register</a>
        </div>
      </div>
      <nav aria-label="Main mobile" className="lg:hidden flex gap-1 overflow-x-auto px-3 pb-2 text-sm font-medium text-ink-soft [scrollbar-width:none]">
        <a href={MERCHANT_URL} className="sm:hidden whitespace-nowrap rounded-full bg-brand-50 px-3 py-1.5 font-semibold text-brand-700">Merchant web</a>
        {NAV.map((n) => <Link key={n.href} href={n.href} className="whitespace-nowrap rounded-full px-3 py-1.5 hover:bg-brand-50">{n.label}</Link>)}
      </nav>
    </header>
  )
}

const FOOTER = [
  { title: "Everyday", links: [["/wallet", "Wallet & transfers"], ["/merchants", "Scan to pay for business"], ["/payment-links", "Payment links & invoices"], ["/contributions", "Stokvels & contributions"]] },
  { title: "Across borders", links: [["/trade", "Cross-border trade"], ["/cross-border", "Send money abroad"], ["/travel", "Flights"], ["/countries", "Countries & currencies"]] },
  { title: "Company", links: [["/about", "About BukkaPay"], ["/how-it-works", "How it works"], ["/pricing", "Pricing"], ["/partners", "Partnerships"], ["/contact", "Contact"]] },
  { title: "Trust", links: [["/security", "Security"], ["/faq", "FAQ"], ["/legal/terms", "Terms"], ["/legal/privacy-policy", "Privacy"], ["/legal", "All legal documents"]] },
]

export function Footer({ settings }: { settings: Site["settings"] }) {
  return (
    <footer className="relative overflow-hidden bg-night text-white">
      <div aria-hidden className="pointer-events-none absolute inset-0 bg-grid opacity-60" />
      <div className="relative mx-auto max-w-6xl px-4 pt-16">
        <div className="grid grid-cols-2 gap-x-6 gap-y-10 md:grid-cols-6">
          <div className="col-span-2">
            <Logo dark />
            <p className="mt-4 max-w-xs text-sm leading-relaxed text-white/60">
              A cash-free wallet for everyday life and cross-border trade. One Africa. One payment network.
            </p>
            <ul className="mt-5 space-y-1 text-sm text-white/60">
              <li><a href={`mailto:${settings.supportEmail}`} className="hover:text-white">{settings.supportEmail}</a></li>
              {settings.pressEmail !== settings.supportEmail && <li><a href={`mailto:${settings.pressEmail}`} className="hover:text-white">{settings.pressEmail}</a></li>}
            </ul>
            <div className="mt-6 flex flex-wrap gap-2 text-sm font-semibold">
              <a href={APP_URL} className="rounded-full bg-white px-4 py-2 text-night transition hover:bg-brand-50">Open web app</a>
              <a href={MERCHANT_URL} className="rounded-full border border-white/20 px-4 py-2 text-white transition hover:bg-white/10">Merchant web</a>
            </div>
            <AppButtons settings={settings} className="mt-4" />
            {settings.socials.length > 0 && (
              <ul className="mt-5 flex flex-wrap gap-3 text-sm font-medium">
                {settings.socials.map((s) => <li key={s.href}><a href={s.href} rel="me noopener" target="_blank" className="text-white/70 hover:text-white">{s.label}</a></li>)}
              </ul>
            )}
          </div>
          {FOOTER.map((col) => (
            <div key={col.title}>
              <p className="text-xs font-semibold uppercase tracking-[0.16em] text-white/40">{col.title}</p>
              <ul className="mt-4 space-y-2.5 text-sm text-white/70">
                {col.links.map(([href, label]) => <li key={href}><Link href={href} className="transition-colors hover:text-white">{label}</Link></li>)}
              </ul>
            </div>
          ))}
        </div>
        <p aria-hidden className="mt-16 select-none text-center font-display text-[18vw] font-extrabold leading-none tracking-tighter text-white/[0.04] md:text-[11rem]">BukkaPay</p>
      </div>
      <div className="relative border-t border-white/10">
        <p className="mx-auto max-w-6xl px-4 py-6 text-xs leading-relaxed text-white/50">
          BukkaPay provides payment technology. Customer funds are held and settled by licensed local financial institutions
          in each country where BukkaPay operates. Features and availability vary by country — see{" "}
          <Link href="/countries" className="underline hover:text-white">Countries & currencies</Link>. © {new Date().getFullYear()} BukkaPay.
        </p>
      </div>
    </footer>
  )
}

export function Eyebrow({ children, dark = false }: { children: ReactNode; dark?: boolean }) {
  return (
    <p className={`inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] ${dark ? "text-brand-300" : "text-brand-600"}`}>
      <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${dark ? "bg-brand-300" : "bg-brand-600"}`} />{children}
    </p>
  )
}

export function Badge({ children, tone = "soon" }: { children: ReactNode; tone?: "soon" | "live" }) {
  const cls = tone === "live" ? "bg-money-soft text-emerald-800" : "bg-amber-100 text-amber-800"
  return <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${cls}`}>{children}</span>
}

export function Section({ eyebrow, title, intro, children, className = "", id, center = false }: {
  eyebrow?: string; title?: string; intro?: string; children?: ReactNode; className?: string; id?: string; center?: boolean
}) {
  return (
    <section id={id} className={`mx-auto max-w-6xl px-4 py-20 sm:py-28 ${className}`}>
      <div className={center ? "mx-auto max-w-3xl text-center" : ""}>
        {eyebrow && <Eyebrow>{eyebrow}</Eyebrow>}
        {title && <h2 className={`mt-3 text-3xl font-semibold leading-tight sm:text-5xl ${center ? "" : "max-w-3xl"}`}>{title}</h2>}
        {intro && <p className={`mt-5 text-lg leading-relaxed text-ink-soft ${center ? "" : "max-w-2xl"}`}>{intro}</p>}
      </div>
      {children && <div className="mt-12">{children}</div>}
    </section>
  )
}

export function PageHero({ eyebrow, title, intro, children }: { eyebrow: string; title: string; intro: string; children?: ReactNode }) {
  return (
    <section className="relative overflow-hidden bg-mesh text-white">
      <div aria-hidden className="pointer-events-none absolute inset-0 bg-grid" />
      <div className="relative mx-auto max-w-6xl px-4 py-20 sm:py-28">
        <Eyebrow dark>{eyebrow}</Eyebrow>
        <h1 className="mt-4 max-w-4xl text-4xl font-semibold leading-[1.05] sm:text-6xl">{title}</h1>
        <p className="mt-6 max-w-2xl text-lg leading-relaxed text-white/70">{intro}</p>
        {children && <div className="mt-10 flex flex-wrap gap-3">{children}</div>}
      </div>
    </section>
  )
}

export function Feature({ title, children, badge }: { title: string; children: ReactNode; badge?: ReactNode }) {
  return (
    <div className="group rounded-3xl border border-line bg-white p-7 shadow-card transition hover:-translate-y-0.5 hover:border-brand-200 hover:shadow-glow">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-lg font-semibold">{title}</h3>
        {badge}
      </div>
      <p className="mt-3 text-sm leading-relaxed text-ink-soft">{children}</p>
    </div>
  )
}

export function Grid({ children, cols = 3 }: { children: ReactNode; cols?: 2 | 3 | 4 }) {
  const c = { 2: "md:grid-cols-2", 3: "md:grid-cols-2 lg:grid-cols-3", 4: "md:grid-cols-2 lg:grid-cols-4" }[cols]
  return <div className={`grid gap-5 ${c}`}>{children}</div>
}

export function ButtonLink({ href, children, variant = "primary" }: { href: string; children: ReactNode; variant?: "primary" | "secondary" | "light" | "ghost-dark" }) {
  const cls = {
    primary: "bg-brand-600 text-white shadow-glow hover:bg-brand-700",
    secondary: "border border-line bg-white text-ink hover:border-brand-200 hover:bg-surface",
    light: "bg-white text-night hover:bg-brand-50",
    "ghost-dark": "border border-white/20 text-white hover:bg-white/10",
  }[variant]
  const base = `group inline-flex h-12 items-center gap-2 rounded-full px-6 text-[15px] font-semibold transition ${cls}`
  const inner = <>{children}<span aria-hidden className="transition-transform group-hover:translate-x-0.5">→</span></>
  return href.startsWith("http")
    ? <a href={href} className={base}>{inner}</a>
    : <Link href={href} className={base}>{inner}</Link>
}

function AppleMark() {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className="h-7 w-7 shrink-0" fill="currentColor">
      <path d="M16.37 12.6c-.02-2.3 1.88-3.4 1.96-3.46-1.07-1.56-2.73-1.78-3.32-1.8-1.41-.14-2.76.83-3.47.83-.72 0-1.82-.81-2.99-.79-1.54.02-2.96.9-3.75 2.27-1.6 2.78-.41 6.89 1.15 9.14.76 1.1 1.67 2.34 2.86 2.3 1.15-.05 1.58-.74 2.97-.74 1.38 0 1.77.74 2.98.72 1.24-.02 2.02-1.12 2.77-2.23.87-1.28 1.23-2.52 1.25-2.58-.03-.01-2.39-.92-2.41-3.66zM14.1 5.86c.63-.77 1.06-1.83.94-2.89-.91.04-2.02.61-2.67 1.37-.59.67-1.1 1.76-.96 2.8 1.01.08 2.05-.52 2.69-1.28z" />
    </svg>
  )
}

function PlayMark() {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className="h-6 w-6 shrink-0">
      <path fill="#34A853" d="M3.6 2.3 13.5 12l-9.9 9.7c-.36-.2-.6-.6-.6-1.1V3.4c0-.5.24-.9.6-1.1z" />
      <path fill="#FBBC04" d="m16.8 8.7-3.3 3.3 3.3 3.3 3.9-2.2c.8-.5.8-1.7 0-2.2l-3.9-2.2z" />
      <path fill="#4285F4" d="M13.5 12 3.6 21.7c.3.2.8.2 1.2 0l12-6.4-3.3-3.3z" />
      <path fill="#EA4335" d="M4.8 2.3c-.4-.2-.9-.2-1.2 0L13.5 12l3.3-3.3-12-6.4z" />
    </svg>
  )
}

function StoreBadge({ href, mark, small, big }: { href: string | null; mark: ReactNode; small: string; big: string }) {
  const body = (
    <>
      {mark}
      <span className="flex flex-col leading-none">
        <span className="text-[10px] font-medium uppercase tracking-wide opacity-80">{href ? small : "Coming soon to"}</span>
        <span className="mt-1 text-[17px] font-semibold tracking-tight">{big}</span>
      </span>
    </>
  )
  const cls = "inline-flex h-14 min-w-[11.5rem] items-center gap-3 rounded-2xl border border-white/15 bg-black px-4 text-white shadow-sm"
  return href
    ? <a href={href} target="_blank" rel="noopener" className={`${cls} transition hover:-translate-y-0.5 hover:bg-night-800`}>{body}</a>
    : <span className={`${cls} cursor-default opacity-90`} title={`${big} app coming soon`}>{body}</span>
}

/** App Store and Google Play buttons. Links come from the admin panel
 *  (Website → Settings); until a link is set the badge says "Coming soon". */
export function AppButtons({ settings, className = "" }: { settings: Site["settings"]; className?: string }) {
  return (
    <div className={`flex flex-wrap gap-3 ${className}`}>
      <StoreBadge href={settings.iosUrl} mark={<AppleMark />} small="Download on the" big="App Store" />
      <StoreBadge href={settings.androidUrl} mark={<PlayMark />} small="Get it on" big="Google Play" />
    </div>
  )
}

export function CtaBand() {
  return (
    <section className="px-4 py-20">
      <div className="relative mx-auto max-w-6xl overflow-hidden rounded-4xl bg-mesh px-8 py-16 text-white sm:px-14">
        <div aria-hidden className="pointer-events-none absolute inset-0 bg-grid" />
        <div className="relative flex flex-col gap-8 md:flex-row md:items-end md:justify-between">
          <div className="max-w-xl">
            <h2 className="text-3xl font-semibold leading-tight sm:text-5xl">Leave cash behind.<br /><span className="text-gradient">Keep the trade moving.</span></h2>
            <p className="mt-4 text-white/70">See where BukkaPay is live today, and where we&apos;re launching next.</p>
          </div>
          <div className="flex flex-wrap gap-3">
            <ButtonLink href={APP_URL} variant="light">Open the web app</ButtonLink>
            <ButtonLink href={MERCHANT_URL} variant="ghost-dark">Merchant web</ButtonLink>
          </div>
        </div>
      </div>
    </section>
  )
}
