"use client"

/** Money health: what the business's own BukkaPay numbers say (refunds, fees, cash buffer, customer concentration,
 *  timing) and what to do about it, plus a 30-day cash-flow forecast. Advanced tools follow the plan; locked ones
 *  say what upgrading unlocks. General business-money guidance, not investment advice. */
import Link from "next/link"
import { useParams } from "next/navigation"
import { AreaChart } from "@/components/charts"
import { Card, Notice, PageHeader, Stat } from "@/components/ui"
import { money } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Advice = { tone: "good" | "warn" | "info"; title: string; text: string; locked: boolean }
type Health = {
  metrics: { currency: string; sales30: string; sales90: string; payments30: number; averageSale: string; balance: string
    refundRate: number | null; feeRate: number | null; topCustomerShare: number | null; repeatCustomers: number
    customers: number; salesChange: number | null; daysOfSalesInBalance: number | null }
  advice: Advice[]
  forecast: { method: string; next30Sales: string; points: { date: string; sales: string; balance: string }[] } | null
  advancedUnlocked: boolean
}

const TONE: Record<Advice["tone"], string> = {
  good: "border-emerald-200 bg-emerald-50 dark:border-emerald-500/30 dark:bg-emerald-500/10",
  warn: "border-amber-200 bg-amber-50 dark:border-amber-500/30 dark:bg-amber-500/10",
  info: "border-line bg-white dark:border-white/10 dark:bg-white/[0.03]",
}
const ICON: Record<Advice["tone"], string> = { good: "▲", warn: "!", info: "i" }
const compact = (n: number) => Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(n)
const pct = (v: number | null) => (v === null ? "—" : `${v}%`)

export default function MoneyHealthPage() {
  const { id } = useParams<{ id: string }>()
  const { data, error, loading } = useData<Health>(`/merchants/${id}/money-health`)
  const m = data?.metrics
  const c = m?.currency ?? ""

  return (
    <>
      <PageHeader title="Money health" subtitle="How your business money is doing and what to do next — from your own BukkaPay numbers." />
      {error && <Notice tone="error">{error}</Notice>}
      {loading && !data && <p className="text-sm text-ink-muted">Loading…</p>}
      {data && m && (
        <div className="space-y-6">
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <Stat label="Sales, last 30 days" value={money(m.sales30, c)}
                  sub={m.salesChange === null ? "No earlier data" : <span className={m.salesChange >= 0 ? "text-emerald-700" : "text-red-600"}>
                    {m.salesChange >= 0 ? "▲" : "▼"} {Math.abs(m.salesChange)}% vs previous</span>} />
            <Stat label="Balance" value={money(m.balance, c)}
                  sub={m.daysOfSalesInBalance === null ? "—" : `≈ ${m.daysOfSalesInBalance} days of sales`} />
            <Stat label="Refund rate" value={pct(m.refundRate)} sub="Healthy: under 2–3%" />
            <Stat label="Fees" value={pct(m.feeRate)} sub="of this month's sales" />
          </div>

          <div>
            <h2 className="font-display text-lg font-semibold mb-3">What to do next</h2>
            <div className="grid md:grid-cols-2 gap-3">
              {data.advice.map((a) => (
                <div key={a.title} className={`rounded-2xl border px-4 py-3 ${a.locked ? "border-dashed border-line dark:border-white/15" : TONE[a.tone]}`}>
                  <div className="flex items-center gap-2">
                    <span aria-hidden className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold ${
                      a.locked ? "bg-surface text-ink-muted dark:bg-white/10" : a.tone === "good" ? "bg-emerald-600 text-white"
                        : a.tone === "warn" ? "bg-amber-500 text-white" : "bg-brand-600 text-white"}`}>{a.locked ? "🔒" : ICON[a.tone]}</span>
                    <p className="font-semibold">{a.title}</p>
                  </div>
                  {a.locked ? (
                    <p className="mt-2 text-sm text-ink-muted">Part of advanced insights.{" "}
                      <Link className="font-semibold text-brand-700 underline dark:text-brand-300" href={`/m/${id}/plan`}>Upgrade your plan</Link> to unlock.</p>
                  ) : <p className="mt-2 text-sm text-ink-soft dark:text-white/75">{a.text}</p>}
                </div>
              ))}
            </div>
          </div>

          <Card>
            <div className="flex items-baseline justify-between gap-3">
              <p className="font-semibold">Cash-flow forecast — next 30 days</p>
              {data.forecast && <p className="text-sm text-ink-muted">Expected sales {money(data.forecast.next30Sales, c)}</p>}
            </div>
            {data.forecast ? (
              <>
                <p className="text-xs text-ink-muted mb-2">{data.forecast.method} Shown as your balance if nothing is paid out.</p>
                <AreaChart data={data.forecast.points.map((p) => ({
                  label: new Date(p.date).toLocaleDateString(undefined, { day: "numeric", month: "short" }), value: Number(p.balance),
                  tip: `${new Date(p.date).toLocaleDateString()}: balance ≈ ${money(p.balance, c)} (sales ≈ ${money(p.sales, c)})` }))}
                  format={compact} every={5} />
              </>
            ) : data.advancedUnlocked ? (
              <p className="mt-2 text-sm text-ink-muted">Not enough sales history yet. The forecast appears after your first weeks of trading.</p>
            ) : (
              <div className="mt-3 rounded-xl border border-dashed border-line p-6 text-center dark:border-white/15">
                <p className="font-semibold">🔒 See where your balance is heading</p>
                <p className="mt-1 text-sm text-ink-muted">The forecast uses your sales pattern by weekday to project the next 30 days.</p>
                <Link className="mt-3 inline-block rounded-xl bg-brand-600 px-4 py-2 text-sm font-semibold text-white" href={`/m/${id}/plan`}>Unlock with a higher plan</Link>
              </div>
            )}
          </Card>

          <Card>
            <p className="font-semibold">Customers</p>
            <p className="mt-1 text-sm text-ink-muted">
              {m.customers} paying customers in the last 30 days, {m.repeatCustomers} came back.
              {m.topCustomerShare !== null && ` Your biggest customer is ${m.topCustomerShare}% of sales.`}
            </p>
            <p className="mt-3 text-xs text-ink-muted">General guidance from your BukkaPay records — not financial, tax or investment advice for your situation. Speak to an accountant for that.</p>
          </Card>
        </div>
      )}
    </>
  )
}
