import { useState } from "react"
import { useLocation } from "wouter"
import { BadgeCheck, Search, X } from "lucide-react"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { DataTable, Page, Pager, Section, StatusBadge, useApi, when } from "@/components/network/kit"
import { countryName } from "@/lib/countries"

type Row = {
  id: string; name: string; email: string; username: string; walletId: string; phone: string | null
  verified: boolean; frozen: boolean; status: string; createdAt: string
  kycLevel: number | null; accountType: string | null; residenceCountry: string | null
}

const KYC_LABEL = (n: number | null) => (!n ? "Not verified" : n === 1 ? "Basic" : n >= 3 ? "Full" : "Verified")

/** Customers and businesses. Click a row to open the customer's own page (no popups stacked on the list). */
export default function UsersPage() {
  const [, navigate] = useLocation()
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState("")
  const [q, setQ] = useState("")
  const [status, setStatus] = useState("all")
  const [kyc, setKyc] = useState("all")
  const [type, setType] = useState("all")
  const [sort, setSort] = useState("newest")
  const params: Record<string, unknown> = { page, limit: 50, sort }
  if (q) params.q = q
  if (status !== "all") params.frozen = status === "frozen"
  if (kyc !== "all") params.kyc = kyc
  if (type !== "all") params.accountType = type
  const list = useApi<{ users: Row[]; pagination: { page: number; pages: number; total: number } }>(["users"], "/admin/users", params)
  const reset = (fn: () => void) => { fn(); setPage(1) }

  return (
    <Page title="Users" subtitle={list.data ? `${list.data.pagination.total.toLocaleString()} matching accounts. Search and filters run on the server, across every page.` : "Every customer and business account."}>
      <Section title="Find an account">
        <div className="flex flex-col lg:flex-row gap-3 mb-4">
          <form className="relative flex-1 max-w-md" onSubmit={(e) => { e.preventDefault(); reset(() => setQ(search.trim())) }}>
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-muted-foreground" />
            <Input placeholder="Name, email, @username or wallet ID — press Enter" className="pl-9 pr-8" value={search}
              onChange={(e) => setSearch(e.target.value)} aria-label="Search users" />
            {search && <button type="button" aria-label="Clear search" onClick={() => { setSearch(""); reset(() => setQ("")) }}
              className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground"><X className="w-4 h-4" /></button>}
          </form>
          <Filter label="Account type" value={type} onChange={(v) => reset(() => setType(v))}
            options={[["all", "All accounts"], ["personal", "Personal"], ["business", "Business"]]} />
          <Filter label="KYC" value={kyc} onChange={(v) => reset(() => setKyc(v))}
            options={[["all", "Any KYC"], ["unverified", "Not verified"], ["basic", "Basic"], ["verified", "Verified"]]} />
          <Filter label="Status" value={status} onChange={(v) => reset(() => setStatus(v))}
            options={[["all", "All statuses"], ["active", "Active"], ["frozen", "Frozen"]]} />
          <Filter label="Sort" value={sort} onChange={(v) => reset(() => setSort(v))}
            options={[["newest", "Newest"], ["oldest", "Oldest"], ["name", "Name A–Z"]]} />
        </div>
        <DataTable
          rows={list.data?.users} loading={list.isLoading} error={list.error} rowKey={(u) => u.id}
          empty="No accounts match." onRowClick={(u) => navigate(`/users/${u.id}`)}
          columns={[
            { header: "Account", cell: (u) => <div><p className="font-medium">{u.name || "—"}</p><p className="text-xs text-muted-foreground">{u.email}</p></div> },
            { header: "Type", cell: (u) => <span className="capitalize">{u.accountType ?? "personal"}</span> },
            { header: "Country", cell: (u) => u.residenceCountry ? countryName(u.residenceCountry) : "—" },
            { header: "KYC", cell: (u) => <span className={`inline-flex items-center gap-1 ${(u.kycLevel ?? 0) >= 2 ? "text-emerald-600" : "text-muted-foreground"}`}>{(u.kycLevel ?? 0) >= 2 && <BadgeCheck className="w-3.5 h-3.5" />}{KYC_LABEL(u.kycLevel)}</span> },
            { header: "Status", cell: (u) => <StatusBadge value={u.frozen ? "frozen" : "active"} /> },
            { header: "Joined", cell: (u) => <span className="text-xs text-muted-foreground whitespace-nowrap">{when(u.createdAt)}</span> },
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
      <SelectTrigger className="w-full lg:w-40" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{options.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent>
    </Select>
  )
}
