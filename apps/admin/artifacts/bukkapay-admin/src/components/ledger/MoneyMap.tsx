import { useState } from "react"
import { AlertTriangle, ArrowDownToLine, ArrowUpFromLine, Banknote, CreditCard, Globe2, Landmark, PiggyBank, Send, ShieldCheck, Store, Wallet } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Section, money, useAction, useApi } from "@/components/network/kit"

type Bal = { label: string; currency: string; balance: string; count?: number; walletType?: string }
type Profit = { revenue: string; costs: string; net: string; streams: { stream: string; amount: string }[] }
type Flow = { currency: string; amount: string; count: number }
type MoneyMapData = {
  asOf: string; days: number
  balances: { customer: Bal[]; in_flight: Bal[]; custody: Bal[]; payables: Bal[]; fx: Bal[]; profits: Record<string, Profit> }
  flows: Record<string, Flow[]> & { card_spend: Record<string, Flow[]>; card_refunds: Flow[] }
}
type Integrity = { ok: boolean; entriesChecked: number; sealedOk: number; legacyUnsealed: number; tampered: { reference: string; kind: string }[]; unbalanced: { reference: string }[]; projectionMismatches: { check: string; account: string; balance: string; expected: string }[] }

function WalletCard({ icon: Icon, title, hint, rows, tone = "default" }: {
  icon: any; title: string; hint: string; rows: { label?: string; currency: string; amount: string; sub?: string }[]; tone?: "default" | "good" | "warn"
}) {
  const ring = tone === "good" ? "border-emerald-300 dark:border-emerald-800" : tone === "warn" ? "border-amber-300 dark:border-amber-800" : "border-border"
  return (
    <div className={`rounded-2xl border ${ring} bg-card p-4 space-y-2`}>
      <div className="flex items-center gap-2"><Icon className="w-5 h-5 text-primary" /><p className="font-semibold">{title}</p></div>
      <p className="text-xs text-muted-foreground">{hint}</p>
      {rows.length === 0 && <p className="text-sm text-muted-foreground">Nothing yet.</p>}
      {rows.map((r, i) => (
        <div key={i} className="flex items-baseline justify-between gap-3 text-sm">
          <span className="text-muted-foreground">{r.label ?? r.currency}{r.sub ? <span className="text-xs"> · {r.sub}</span> : null}</span>
          <span className="font-semibold tabular-nums">{money(r.amount, r.currency)}</span>
        </div>
      ))}
    </div>
  )
}

const flowRows = (f?: Flow[]) => (f ?? []).map((x) => ({ currency: x.currency, amount: x.amount, sub: `${x.count.toLocaleString()} ${x.count === 1 ? "payment" : "payments"}` }))

/** The ledger as wallets: where every rand / dollar is and how it moved. */
export default function MoneyMap() {
  const [days, setDays] = useState(30)
  const q = useApi<MoneyMapData>(["money-map", days], "/admin/ledger/money-map", { days })
  const check = useAction()
  const [integrity, setIntegrity] = useState<Integrity | null>(null)
  const b = q.data?.balances
  const f = q.data?.flows
  const custodyBy = (label: string) => (b?.custody ?? []).filter((x) => x.label === label).map((x) => ({ currency: x.currency, amount: x.balance }))

  return (
    <>
      <Section title="Money map (balances now)" actions={
        <Button size="sm" variant="outline" disabled={check.isPending}
          onClick={() => check.mutate({ url: "/admin/ledger/integrity" }, { onSuccess: (r: any) => setIntegrity(r.data) })}>
          <ShieldCheck className="w-4 h-4 mr-2" />{check.isPending ? "Verifying…" : "Verify ledger integrity"}
        </Button>
      }>
        {integrity && (
          <div className={`mb-4 rounded-xl border p-3 text-sm ${integrity.ok ? "border-emerald-300 bg-emerald-50 dark:bg-emerald-950/30" : "border-red-300 bg-red-50 dark:bg-red-950/30"}`}>
            {integrity.ok
              ? <p><b>Ledger intact.</b> {integrity.entriesChecked.toLocaleString()} entries checked · {integrity.sealedOk.toLocaleString()} seals valid · {integrity.legacyUnsealed.toLocaleString()} posted before sealing · every balance matches its postings.</p>
              : <div className="space-y-1"><p className="flex items-center gap-2 font-semibold text-red-700"><AlertTriangle className="w-4 h-4" />Integrity problem found — investigate now.</p>
                {integrity.tampered.length > 0 && <p>Seal mismatch (edited or forged outside the API): {integrity.tampered.slice(0, 10).map((t) => t.reference).join(", ")}</p>}
                {integrity.unbalanced.length > 0 && <p>Unbalanced entries: {integrity.unbalanced.slice(0, 10).map((t) => t.reference).join(", ")}</p>}
                {integrity.projectionMismatches.length > 0 && <p>Balance ≠ postings: {integrity.projectionMismatches.slice(0, 10).map((m) => `${m.account} (${m.balance} vs ${m.expected})`).join(", ")}</p>}
              </div>}
          </div>
        )}
        {q.isLoading && <p className="text-muted-foreground">Loading…</p>}
        {b && (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <WalletCard icon={Wallet} title="Customer money" hint="What customers and merchants hold with us (a liability: it is theirs)."
              rows={b.customer.map((x) => ({ label: x.label, currency: x.currency, amount: x.balance, sub: `${(x.count ?? 0).toLocaleString()}` }))} />
            <WalletCard icon={Landmark} title="Yellow Card custody" hint="Client money safeguarded at Yellow Card, per currency." tone="good"
              rows={custodyBy("Yellow Card custody")} />
            <WalletCard icon={CreditCard} title="Rain USDC float" hint="Pooled collateral Rain uses to settle Visa card spend." tone="good"
              rows={custodyBy("Rain USDC float")} />
            <WalletCard icon={PiggyBank} title="Profits wallet" hint="BukkaPay's own money: revenue minus costs, all time." tone="good"
              rows={Object.entries(b.profits).map(([ccy, p]) => ({ label: `Net (revenue ${money(p.revenue, ccy)} − costs ${money(p.costs, ccy)})`, currency: ccy, amount: p.net }))} />
            <WalletCard icon={Banknote} title="In flight" hint="Still customers' money: card payments and withdrawals not yet settled." tone="warn"
              rows={b.in_flight.map((x) => ({ label: x.label, currency: x.currency, amount: x.balance }))} />
            <WalletCard icon={Store} title="Owed to partners" hint="Card settlement due to Rain / Visa and other partners."
              rows={b.payables.map((x) => ({ label: x.label, currency: x.currency, amount: x.balance }))} />
            {(b.custody.some((x) => !["Yellow Card custody", "Rain USDC float"].includes(x.label))) && (
              <WalletCard icon={Landmark} title="Other custody" hint="Local bank and mobile-money floats."
                rows={b.custody.filter((x) => !["Yellow Card custody", "Rain USDC float"].includes(x.label)).map((x) => ({ label: x.label, currency: x.currency, amount: x.balance }))} />
            )}
            {b.fx.length > 0 && <WalletCard icon={Globe2} title="FX book" hint="Open positions from conversions (positive = we hold more of this currency)."
              rows={b.fx.map((x) => ({ currency: x.currency, amount: x.balance }))} />}
          </div>
        )}
        {b && Object.keys(b.profits).length > 0 && (
          <div className="mt-4 rounded-2xl border bg-card p-4">
            <p className="font-semibold mb-2">Profits by stream (all time)</p>
            <div className="grid gap-x-8 gap-y-1 md:grid-cols-2 text-sm">
              {Object.entries(b.profits).flatMap(([ccy, p]) => p.streams.map((s) => (
                <div key={ccy + s.stream} className="flex justify-between"><span className="text-muted-foreground">{s.stream}</span><span className={`tabular-nums ${Number(s.amount) < 0 ? "text-red-600" : ""}`}>{money(s.amount, ccy)}</span></div>
              )))}
            </div>
          </div>
        )}
      </Section>

      <Section title="Money movement" actions={
        <div className="flex gap-2">{[1, 7, 30, 90].map((d) => <Button key={d} size="sm" variant={days === d ? "default" : "outline"} onClick={() => setDays(d)}>{d === 1 ? "Today" : `${d} days`}</Button>)}</div>
      }>
        {f && (
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            <WalletCard icon={ArrowDownToLine} title="Deposits" hint="Top-ups and cash-in credited to wallets." rows={flowRows(f.deposits)} />
            <WalletCard icon={ArrowUpFromLine} title="Withdrawals" hint="To bank / mobile money and agent cash-out (requested)." rows={flowRows(f.withdrawals)} />
            <WalletCard icon={Send} title="Sent locally" hint="Between BukkaPay customers in the same country." rows={flowRows(f.sent_local)} />
            <WalletCard icon={Globe2} title="Sent to other countries" hint="Send-abroad and payouts to foreign banks." rows={flowRows(f.sent_abroad)} />
            <WalletCard icon={CreditCard} title="Card: in-store swipes" hint="Chip, contactless and phone wallet (cleared)." rows={flowRows(f.card_spend?.in_store)} />
            <WalletCard icon={Globe2} title="Card: online payments" hint="E-commerce and subscriptions (cleared)." rows={flowRows(f.card_spend?.online)} />
            {(f.card_spend?.atm?.length ?? 0) > 0 && <WalletCard icon={Banknote} title="Card: ATM" hint="Cash from ATMs." rows={flowRows(f.card_spend?.atm)} />}
            <WalletCard icon={Store} title="Merchant payments" hint="QR, payment links and trade." rows={flowRows(f.merchant_payments)} />
            <WalletCard icon={Wallet} title="LB ⇄ IB moves" hint="Customers moving between their own wallets." rows={flowRows(f.wallet_moves)} />
            {(f.withdrawals_returned?.length ?? 0) > 0 && <WalletCard icon={ArrowDownToLine} title="Withdrawals returned" hint="Failed payouts credited back." tone="warn" rows={flowRows(f.withdrawals_returned)} />}
            {(f.card_refunds?.length ?? 0) > 0 && <WalletCard icon={CreditCard} title="Card refunds" hint="Merchant refunds back to wallets." rows={flowRows(f.card_refunds)} />}
          </div>
        )}
      </Section>
    </>
  )
}
