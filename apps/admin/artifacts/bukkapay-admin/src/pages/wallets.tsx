import { useState } from "react"
import { useLocation } from "wouter"
import { Search, X } from "lucide-react"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { DataTable, Page, Pager, Section, Stat, StatusBadge, money, useApi, when } from "@/components/network/kit"

type Wallet = {
  id: string; userId: string; userName: string; userEmail: string; title: string; currency: string
  balance: string; held: string; walletType: string | null; status: string; flagged: boolean
  cardStatus: string | null; createdAt: string
}
type Overview = { walletType: string | null; currency: string; count: number; balance: string; funded: number; frozen: number; blocked: number; flagged: number }

export const TYPE_LABEL: Record<string, string> = { core_usd: "IB · USD", local_sub: "LB · Local", extra: "Other" }

export function WalletType({ value }: { value: string | null }) {
  const v = value ?? "extra"
  const tone = v === "core_usd" ? "bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-200"
    : v === "local_sub" ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
      : "bg-muted text-muted-foreground"
  return <span className={`rounded-md px-2 py-0.5 text-xs font-semibold ${tone}`}>{TYPE_LABEL[v] ?? v}</span>
}

/** Every customer wallet: IB (USD, funds the card) and LB (local), with what is held for pending payments. */
export default function WalletsPage() {
  const [, navigate] = useLocation()
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState("")
  const [term, setTerm] = useState("")
  const [walletType, setWalletType] = useState("all")
  const [status, setStatus] = useState("all")
  const [currency, setCurrency] = useState("all")
  const [sort, setSort] = useState("newest")
  const overview = useApi<Overview[]>(["wallets-overview"], "/admin/wallets/overview")
  const params: Record<string, unknown> = { page, limit: 50, sort }
  if (term) params.search = term
  if (walletType !== "all") params.walletType = walletType
  if (status !== "all") params.status = status
  if (currency !== "all") params.currency = currency
  const list = useApi<{ wallets: Wallet[]; pagination: { page: number; pages: number; total: number } }>(["wallets"], "/admin/wallets", params)
  const currencies = Array.from(new Set((overview.data ?? []).map((o) => o.currency))).sort()
  const reset = (fn: () => void) => { fn(); setPage(1) }

  return (
    <Page title="Wallets" subtitle="Customer wallets: IB (USD, funds the Visa card) and LB (local currency). Balances are what customers can spend now; 'held' is money reserved for card payments and withdrawals in progress. Currencies are never added together.">
      <Section title="Totals by wallet type">
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          {overview.isLoading && <Stat label="Loading" value="…" />}
          {(overview.data ?? []).map((o) => (
            <Stat key={`${o.walletType}-${o.currency}`}
              label={`${o.walletType === "core_usd" ? "IB · International" : o.walletType === "local_sub" ? "LB · Local" : "Other wallets"} · ${o.currency}`}
              value={<div><div>{money(o.balance, o.currency)}</div>
                <div className="text-xs font-normal text-muted-foreground mt-1">
                  {o.count.toLocaleString()} wallets · {o.funded.toLocaleString()} funded
                  {o.frozen ? ` · ${o.frozen} frozen` : ""}{o.blocked ? ` · ${o.blocked} blocked` : ""}{o.flagged ? ` · ${o.flagged} flagged` : ""}
                </div></div>} />
          ))}
        </div>
      </Section>

      <Section title="All wallets">
        <div className="flex flex-col lg:flex-row gap-3 mb-4">
          <form className="relative flex-1 max-w-md" onSubmit={(e) => { e.preventDefault(); reset(() => setTerm(search.trim())) }}>
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
            <Input placeholder="Owner name, email or wallet ID — press Enter" className="pl-9 pr-8" value={search}
              onChange={(e) => setSearch(e.target.value)} aria-label="Search wallets" />
            {search && <button type="button" aria-label="Clear search" onClick={() => { setSearch(""); reset(() => setTerm("")) }}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground"><X className="w-4 h-4" /></button>}
          </form>
          <Filter value={walletType} onChange={(v) => reset(() => setWalletType(v))} label="Type"
            options={[["all", "All types"], ["core_usd", "IB · USD"], ["local_sub", "LB · Local"], ["extra", "Other"]]} />
          <Filter value={currency} onChange={(v) => reset(() => setCurrency(v))} label="Currency"
            options={[["all", "All currencies"], ...currencies.map((c) => [c, c] as [string, string])]} />
          <Filter value={status} onChange={(v) => reset(() => setStatus(v))} label="Status"
            options={[["all", "All statuses"], ["active", "Active"], ["funded", "With money"], ["frozen", "Frozen"], ["blocked", "Blocked"], ["flagged", "Flagged"]]} />
          <Filter value={sort} onChange={(v) => reset(() => setSort(v))} label="Sort"
            options={[["newest", "Newest"], ["oldest", "Oldest"], ["balance_desc", "Highest balance"], ["balance_asc", "Lowest balance"]]} />
        </div>
        <DataTable
          rows={list.data?.wallets} loading={list.isLoading} error={list.error} rowKey={(w) => w.id}
          empty="No wallets match these filters."
          onRowClick={(w) => navigate(`/wallets/${w.id}`)}
          columns={[
            { header: "Owner", cell: (w) => <div><p className="font-medium">{w.userName || "—"}</p><p className="text-xs text-muted-foreground">{w.userEmail}</p></div> },
            { header: "Wallet", cell: (w) => <div className="space-y-1"><WalletType value={w.walletType} /><p className="font-mono text-[11px] text-muted-foreground">{w.id.slice(0, 8)}</p></div> },
            { header: "Balance", className: "text-right tabular-nums", cell: (w) => <span className="font-semibold">{money(w.balance, w.currency)}</span> },
            { header: "Held", className: "text-right tabular-nums", cell: (w) => Number(w.held) ? money(w.held, w.currency) : <span className="text-muted-foreground">—</span> },
            { header: "Card", cell: (w) => <StatusBadge value={w.cardStatus} /> },
            { header: "Status", cell: (w) => <div className="flex gap-1"><StatusBadge value={w.status} />{w.flagged && <StatusBadge value="flagged" />}</div> },
            { header: "Opened", cell: (w) => <span className="text-xs text-muted-foreground whitespace-nowrap">{when(w.createdAt)}</span> },
          ]}
        />
        {list.data && <Pager page={list.data.pagination.page} pages={list.data.pagination.pages} total={list.data.pagination.total} onPage={setPage} />}
      </Section>
    </Page>
  )
}

function Filter({ value, onChange, options, label }: { value: string; onChange: (v: string) => void; options: [string, string][]; label: string }) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="w-full lg:w-44" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{options.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent>
    </Select>
  )
}
