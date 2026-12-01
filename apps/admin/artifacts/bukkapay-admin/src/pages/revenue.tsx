import { useMemo, useState } from "react"
import { Calculator, Plus, Save } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { api } from "@/lib/api"
import { DataTable, Page, Section, Stat, errorMessage, money, useAction, useApi } from "@/components/network/kit"

type Stream = { family: string; label: string; type: "revenue" | "expense"; amount: string; previous: string; byActivity: { kind: string; amount: string }[] }
type CurrencyBlock = { currency: string; revenue: string; costs: string; net: string; streams: Stream[]; daily: { day: string; net: string }[] }
type Model = { family: string; label: string; model: string; payer: string; how: string; products: string[] }
type Overview = { days: number; since: string; currencies: CurrencyBlock[]; models: Model[]; costs: { family: string; label: string; how: string }[] }
type Rule = { id: string; country: string | null; currency: string | null; method: string | null; customerType: string | null; percentage: string; fixed: string; cap: string | null; minAmount: string | null; maxAmount: string | null; effectiveFrom: string | null; scheduled: boolean }
type Product = { product: string; stream: string | null; payer: string | null; creatable: boolean; rules: Rule[] }
type Settings = Record<string, Record<string, number | boolean>>

const TABS = [["overview", "Revenue"], ["models", "Revenue models"], ["pricing", "Pricing"], ["policy", "Policy"], ["simulator", "Simulator"]] as const
const PRODUCT_LABEL: Record<string, string> = {
  move_lb_to_ib: "Move LB → IB (fee on top)", move_ib_to_lb: "Move IB → LB (fee on top)", fx_swap: "FX swap spread",
  fx_deposit_conversion: "Deposit auto-convert spread", fx_withdrawal_conversion: "Withdrawal conversion spread",
  withdrawal: "Withdrawal to bank / mobile money", deposit: "Deposit (top-up)", funding: "Funding (legacy)",
  cross_border: "Send abroad", payout: "Payout to bank abroad", p2p: "Send to BukkaPay user", payment_link: "Payment link",
  merchant_payment: "Merchant payment (MDR)", card_issuance: "Card issuance", card_maintenance: "Card maintenance (monthly)",
  card_foreign_transaction: "Card foreign transaction", card_atm_withdrawal: "Card ATM withdrawal", cash_out: "Agent cash-out (customer fee, split with agent)",
  cash_in: "Cash deposit at an agent (customer fee, split with agent)",
  fx_payment_link_conversion: "Payment link conversion spread", fx_travel_conversion: "Flight fare conversion spread",
  trade_escrow: "Trade escrow", contribution_payout: "Stokvel payout", account_monthly: "Account fee (retired)",
}

/** Revenue models, what each earned, every price, policy and a simulator — one page, tabs, no stacked popups. */
export default function RevenuePage() {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("overview")
  const [days, setDays] = useState(30)
  return (
    <Page title="Revenue & pricing" subtitle="How BukkaPay earns, what each model earned (from the ledger, per currency, never added across currencies), and every live price. Customers have no subscription; only merchants have plans.">
      <div className="flex flex-wrap gap-2 border-b border-border pb-2" role="tablist">
        {TABS.map(([k, l]) => (
          <Button key={k} role="tab" aria-selected={tab === k} size="sm" variant={tab === k ? "default" : "ghost"} onClick={() => setTab(k)}>{l}</Button>
        ))}
      </div>
      {tab === "overview" && <RevenueOverview days={days} setDays={setDays} />}
      {tab === "models" && <Models />}
      {tab === "pricing" && <Pricing />}
      {tab === "policy" && <Policy />}
      {tab === "simulator" && <Simulator />}
    </Page>
  )
}

function delta(cur: string, prev: string) {
  const c = Number(cur), p = Number(prev)
  if (!p) return c ? <span className="text-emerald-600 text-xs">new</span> : null
  const pct = ((c - p) / Math.abs(p)) * 100
  return <span className={`text-xs ${pct >= 0 ? "text-emerald-600" : "text-red-600"}`}>{pct >= 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(0)}%</span>
}

function RevenueOverview({ days, setDays }: { days: number; setDays: (d: number) => void }) {
  const q = useApi<Overview>(["revenue-overview", days], "/admin/revenue/overview", { days })
  return (
    <>
      <div className="flex gap-2">
        {[7, 30, 90, 365].map((d) => <Button key={d} size="sm" variant={days === d ? "default" : "outline"} onClick={() => setDays(d)}>{d === 365 ? "1 year" : `${d} days`}</Button>)}
      </div>
      {q.isLoading && <p className="text-muted-foreground">Loading…</p>}
      {q.data && q.data.currencies.length === 0 && <p className="text-muted-foreground">No revenue booked in this period yet.</p>}
      {q.data?.currencies.map((c) => {
        const max = Math.max(1, ...c.daily.map((d) => Math.abs(Number(d.net))))
        return (
          <Section key={c.currency} title={`${c.currency}`}>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
              <Stat label="Revenue" value={money(c.revenue, c.currency)} tone="good" />
              <Stat label="Costs (agent commissions, rail fees)" value={money(c.costs, c.currency)} />
              <Stat label="Net (profit)" value={money(c.net, c.currency)} tone={Number(c.net) >= 0 ? "good" : "bad"} />
            </div>
            {c.daily.length > 1 && (
              <div className="mt-4 rounded-2xl border bg-card p-4">
                <p className="text-xs text-muted-foreground mb-2">Net per day</p>
                <div className="flex items-end gap-[2px] h-24" aria-label={`Daily net revenue in ${c.currency}`}>
                  {c.daily.map((d) => (
                    <div key={d.day} title={`${d.day}: ${money(d.net, c.currency)}`} className={`flex-1 rounded-t ${Number(d.net) >= 0 ? "bg-primary/70" : "bg-red-500/70"}`}
                      style={{ height: `${Math.max(2, (Math.abs(Number(d.net)) / max) * 100)}%` }} />
                  ))}
                </div>
              </div>
            )}
            <div className="mt-4">
              <DataTable rows={c.streams} rowKey={(s) => s.family}
                columns={[
                  { header: "Stream", cell: (s) => <div><p className="font-medium">{s.label}</p>{s.type === "expense" && <p className="text-xs text-muted-foreground">cost</p>}</div> },
                  { header: `Last ${days} days`, className: "text-right tabular-nums", cell: (s) => <span className={Number(s.amount) < 0 ? "text-red-600" : "font-semibold"}>{money(s.amount, c.currency)}</span> },
                  { header: "Before", className: "text-right tabular-nums text-muted-foreground", cell: (s) => money(s.previous, c.currency) },
                  { header: "Change", cell: (s) => delta(s.amount, s.previous) },
                  { header: "Earned from", cell: (s) => <p className="text-xs text-muted-foreground max-w-md">{s.byActivity.slice(0, 4).map((a) => `${a.kind.replace(/_/g, " ")} ${money(a.amount, c.currency)}`).join(" · ")}</p> },
                ]} />
            </div>
          </Section>
        )
      })}
    </>
  )
}

function Models() {
  const q = useApi<Overview>(["revenue-overview", 30], "/admin/revenue/overview", { days: 30 })
  return (
    <Section title="How BukkaPay earns">
      <DataTable rows={q.data?.models} loading={q.isLoading} rowKey={(m) => m.family}
        columns={[
          { header: "Stream", cell: (m) => <p className="font-semibold">{m.label}</p> },
          { header: "Model", cell: (m) => m.model },
          { header: "Who pays", cell: (m) => m.payer },
          { header: "Where it comes from", cell: (m) => <p className="text-sm text-muted-foreground max-w-md">{m.how}</p> },
          { header: "Priced by", cell: (m) => <p className="text-xs font-mono">{m.products.join(", ") || "—"}</p> },
        ]} />
      <p className="text-xs text-muted-foreground mt-3">Costs: {q.data?.costs.map((c) => `${c.label} (${c.how})`).join(" · ")}</p>
    </Section>
  )
}

function Pricing() {
  const q = useApi<Product[]>(["pricing-catalogue"], "/admin/pricing/catalogue")
  const act = useAction([["pricing-catalogue"], ["fees"]])
  const [adding, setAdding] = useState<string | null>(null)
  const [form, setForm] = useState({ countryCode: "", currency: "", percentage: "0", fixed: "0", cap: "", customerType: "" })
  const products = useMemo(() => (q.data ?? []).filter((p) => p.product !== "account_monthly" || p.rules.length), [q.data])

  return (
    <Section title="Live prices by product">
      <p className="text-sm text-muted-foreground mb-3">The most specific rule wins at checkout (country + currency over currency over global). Changing a price = add a new rule, then retire the old one — history stays exact. Retiring needs your danger code if the API asks.</p>
      {q.isLoading && <p className="text-muted-foreground">Loading…</p>}
      <div className="space-y-3">
        {products.map((p) => (
          <div key={p.product} className="rounded-2xl border bg-card p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <p className="font-semibold">{PRODUCT_LABEL[p.product] ?? p.product} <span className="font-mono text-xs text-muted-foreground">({p.product})</span></p>
                <p className="text-xs text-muted-foreground">{p.stream ?? "—"}{p.payer ? ` · paid by ${p.payer}` : ""}</p>
              </div>
              {p.creatable && <Button size="sm" variant={adding === p.product ? "default" : "outline"} onClick={() => setAdding(adding === p.product ? null : p.product)}><Plus className="w-4 h-4 mr-1" />New price</Button>}
            </div>
            {p.rules.length === 0
              ? <p className="text-sm text-muted-foreground mt-2">No live rule: free.</p>
              : (
                <div className="mt-2 overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead><tr className="text-left text-muted-foreground"><th className="py-1 pr-3">Where</th><th className="pr-3">Who</th><th className="pr-3 text-right">%</th><th className="pr-3 text-right">Fixed</th><th className="pr-3 text-right">Cap</th><th></th></tr></thead>
                    <tbody>
                      {p.rules.map((r) => (
                        <tr key={r.id} className="border-t">
                          <td className="py-1.5 pr-3">{r.country ?? "All countries"} · {r.currency ?? "any currency"}{r.method ? ` · ${r.method}` : ""}{r.scheduled ? " · scheduled" : ""}</td>
                          <td className="pr-3 capitalize">{r.customerType ?? "everyone"}</td>
                          <td className="pr-3 text-right tabular-nums">{Number(r.percentage) ? `${Number(r.percentage)}%` : "—"}</td>
                          <td className="pr-3 text-right tabular-nums">{Number(r.fixed) ? money(r.fixed, r.currency) : "—"}</td>
                          <td className="pr-3 text-right tabular-nums">{r.cap ? money(r.cap, r.currency) : "—"}</td>
                          <td className="text-right"><Button size="sm" variant="ghost" onClick={() => act.mutate({ url: `/admin/network/fees/${r.id}/retire`, success: "Price retired" })}>Retire</Button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            {adding === p.product && (
              <div className="mt-3 grid grid-cols-2 md:grid-cols-7 gap-2 items-end rounded-xl bg-muted/40 p-3">
                {([["countryCode", "Country (ZA)"], ["currency", "Currency (ZAR)"], ["percentage", "%"], ["fixed", "Fixed"], ["cap", "Cap"]] as const).map(([k, l]) => (
                  <label key={k} className="text-xs space-y-1"><span>{l}</span>
                    <Input value={(form as any)[k]} onChange={(e) => setForm((f) => ({ ...f, [k]: k === "countryCode" || k === "currency" ? e.target.value.toUpperCase() : e.target.value }))} /></label>
                ))}
                <label className="text-xs space-y-1"><span>Who</span>
                  <select className="w-full h-10 rounded-md border border-input bg-background px-2" value={form.customerType} onChange={(e) => setForm((f) => ({ ...f, customerType: e.target.value }))}>
                    <option value="">Everyone</option><option value="personal">Personal</option><option value="business">Business</option>
                  </select></label>
                <Button disabled={act.isPending} onClick={() => act.mutate({
                  url: "/admin/network/fees", success: "Price added",
                  body: { product: p.product, countryCode: form.countryCode || null, currency: form.currency || null,
                          percentage: form.percentage || "0", fixed: form.fixed || "0", cap: form.cap || null, customerType: form.customerType || null },
                }, { onSuccess: () => setAdding(null) })}>Add</Button>
              </div>
            )}
          </div>
        ))}
      </div>
    </Section>
  )
}

const LABELS: Record<string, string> = {
  min_spread_bps: "Minimum FX spread (basis points)", max_rate_age_hours: "Pause a pair if its rate is older than (hours)",
  reverse_window_hours: "Round-trip protection window (hours)", max_swaps_per_day: "Max swaps per customer per day",
  feed_enabled: "Live FX feed on", commission_pct: "Agent commission (% of fee)",
  cash_in_agent_share_pct: "Agent's share of the cash-in fee (%)", cash_out_agent_share_pct: "Agent's share of the cash-out fee (%)",
  cash_in_commission_bps: "Extra BukkaPay-paid cash-in bonus (basis points)", code_ttl_minutes: "Cash-out code valid for (minutes)",
  max_code_attempts: "Wrong codes before an agent is locked out", cash_daily_limit_kyc1: "AML: daily cash limit, basic KYC",
  cash_daily_limit_kyc2: "AML: daily cash limit, verified", cash_daily_limit_kyc3: "AML: daily cash limit, fully verified",
}

function Policy() {
  const { data, isLoading } = useApi<Settings>(["pricing-settings"], "/admin/pricing/settings")
  const action = useAction([["pricing-settings"]])
  const [draft, setDraft] = useState<Settings>({})
  const value = (g: string, k: string) => draft[g]?.[k] ?? data?.[g]?.[k]
  const set = (g: string, k: string, v: number | boolean) => setDraft((d) => ({ ...d, [g]: { ...d[g], [k]: v } }))
  return (
    <Section title="Pricing policy">
      {isLoading || !data ? <p className="text-sm text-muted-foreground">Loading…</p> : (
        <div className="grid md:grid-cols-2 gap-4">
          {Object.entries(data).map(([group, fields]) => (
            <div key={group} className="bg-card border border-border rounded-2xl p-4 space-y-3">
              <p className="font-semibold">{group === "fx" ? "FX" : group === "agents" ? "Cash agents" : group}</p>
              {Object.keys(fields).map((k) => {
                const v = value(group, k)
                return (
                  <label key={k} className="flex items-center justify-between gap-3 text-sm">
                    <span>{LABELS[k] ?? k.replace(/_/g, " ")}</span>
                    {typeof v === "boolean"
                      ? <input type="checkbox" className="h-4 w-4" checked={v} onChange={(e) => set(group, k, e.target.checked)} />
                      : <Input type="number" className="w-28" value={String(v ?? "")} onChange={(e) => set(group, k, Number(e.target.value))} />}
                  </label>
                )
              })}
              <Button size="sm" disabled={!draft[group] || action.isPending} onClick={async () => {
                await action.mutateAsync({ method: "patch", url: `/admin/pricing/settings/${group}`, body: draft[group], success: "Policy saved" })
                setDraft((d) => { const { [group]: _, ...rest } = d; return rest })
              }}><Save className="w-4 h-4 mr-2" />Save</Button>
            </div>
          ))}
        </div>
      )}
    </Section>
  )
}

function Simulator() {
  const cat = useApi<Product[]>(["pricing-catalogue"], "/admin/pricing/catalogue")
  const [form, setForm] = useState({ product: "move_lb_to_ib", amount: "1000", currency: "ZAR", country: "ZA", customerType: "personal" })
  const [result, setResult] = useState<{ fee: string; ruleId?: string | null } | null>(null)
  const [err, setErr] = useState<string | null>(null)
  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }))
  const run = async () => {
    setErr(null)
    try { setResult((await api.post("/admin/pricing/simulate", { ...form, customerType: form.customerType || null })).data) }
    catch (e) { setResult(null); setErr(errorMessage(e)) }
  }
  return (
    <Section title="What would a customer pay?">
      <div className="bg-card border border-border rounded-2xl p-4 space-y-3">
        <div className="grid grid-cols-2 md:grid-cols-6 gap-2 items-end">
          <label className="text-sm space-y-1 md:col-span-2"><span className="font-semibold">Product</span>
            <select className="w-full h-10 rounded-md border border-input bg-background px-2" value={form.product} onChange={(e) => set("product", e.target.value)}>
              {(cat.data ?? []).filter((p) => p.creatable).map((p) => <option key={p.product} value={p.product}>{PRODUCT_LABEL[p.product] ?? p.product}</option>)}
            </select></label>
          <label className="text-sm space-y-1"><span className="font-semibold">Amount</span><Input value={form.amount} onChange={(e) => set("amount", e.target.value)} /></label>
          <label className="text-sm space-y-1"><span className="font-semibold">Currency</span><Input value={form.currency} onChange={(e) => set("currency", e.target.value.toUpperCase())} /></label>
          <label className="text-sm space-y-1"><span className="font-semibold">Country</span><Input value={form.country} onChange={(e) => set("country", e.target.value.toUpperCase())} /></label>
          <label className="text-sm space-y-1"><span className="font-semibold">Account</span>
            <select className="w-full h-10 rounded-md border border-input bg-background px-2" value={form.customerType} onChange={(e) => set("customerType", e.target.value)}>
              <option value="">Any</option><option value="personal">Personal</option><option value="business">Business</option>
            </select></label>
        </div>
        <Button onClick={run}><Calculator className="w-4 h-4 mr-2" />Calculate</Button>
        {err && <p className="text-sm text-destructive">{err}</p>}
        {result && <div className="text-sm"><p className="text-lg font-semibold">Fee: {money(result.fee, form.currency)}</p>
          <p className="text-muted-foreground">{result.ruleId ? `Rule ${result.ruleId}` : "No matching rule: free."}</p></div>}
      </div>
    </Section>
  )
}
