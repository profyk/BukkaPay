import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, Stat, StatusBadge, errorMessage, useAction, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** Sponsor-bank rail (ISO 20022). Bank payouts to the countries in BANK_RAIL_COUNTRIES wait here until treasury puts
 *  them in a pain.001 payment file, uploads it to the bank's corporate portal (or host-to-host), and imports the bank's
 *  pain.002 status report and camt.053 statement back: payouts are then paid, refunded (rejected) or refunded
 *  (returned) automatically, and the statement's closing balance becomes the bank's proof-of-reserve balance. */

type Account = { id: string; custodianId: string; bank: string | null; purpose: string; currency: string; accountName: string
  accountNumber: string; bankBic: string | null; branchCode: string | null; countryCode: string; status: string }
type BankFile = { id: string; messageId: string; currency: string; payoutCount: number; controlSum: string; status: string
  createdBy: string; createdAt: string; downloadedAt: string | null; statusReportedAt: string | null }
type Import = { id: string; kind: string; messageId: string | null; summary: any; importedBy: string; createdAt: string; statementDate: string | null }
type Overview = { enabledCountries: string[]; waiting: Record<string, number>; accounts: Account[]; files: BankFile[]; imports: Import[] }
type Custodian = { id: string; name: string; countryCode: string }

const KEY = ["bank-rail"]

function outcomes(summary: any): string {
  if (!summary) return ""
  if (summary.outcomes) return Object.entries(summary.outcomes).map(([k, v]) => `${v} ${k}`).join(", ")
  return (summary.statements ?? []).map((s: any) =>
    `${s.account ?? "?"}: ${Object.entries(s.outcomes ?? {}).map(([k, v]) => `${v} ${k}`).join(", ") || "no payouts"}` +
    `${s.closingBalance ? ` · closing ${s.closingBalance}` : ""}${s.matchedAccount ? "" : " · account not registered"}`).join("; ")
}

export default function BankPaymentsPage() {
  const { toast } = useToast()
  const data = useApi<Overview>(KEY, "/admin/bank-rail/overview")
  const custodians = useApi<{ custodians: Custodian[] }>(["custodians"], "/admin/network/custodians")
  const action = useAction([KEY])
  const [adding, setAdding] = useState(false)
  const [importing, setImporting] = useState<"pain002" | "camt053" | null>(null)
  const [busyCcy, setBusyCcy] = useState<string | null>(null)
  const o = data.data

  const download = async (f: BankFile) => {
    try {
      const res = await api.get(`/admin/bank-rail/files/${f.id}/xml`, { responseType: "blob" })
      const url = URL.createObjectURL(res.data as Blob)
      const a = document.createElement("a")
      a.href = url; a.download = `${f.messageId}.xml`; a.click()
      URL.revokeObjectURL(url)
      data.refetch()
    } catch (e) { toast({ title: "Download failed", description: errorMessage(e), variant: "destructive" }) }
  }
  const createFile = async (currency: string) => {
    setBusyCcy(currency)
    try { await action.mutateAsync({ url: "/admin/bank-rail/files", body: { currency }, success: `${currency} payment file created — download it and upload it to the bank` }) }
    catch { /* toasted */ } finally { setBusyCcy(null) }
  }
  const upload = async (kind: "pain002" | "camt053", file: File) => {
    const xml = await file.text()
    try { await action.mutateAsync({ url: "/admin/bank-rail/imports", body: { kind, xml }, success: "Imported" }); setImporting(null) }
    catch { /* toasted */ }
  }

  return (
    <Page title="Bank payments" subtitle="Payouts paid by BukkaPay's sponsor bank in ISO 20022 files: create the file, upload it to the bank, import the bank's status report and statement.">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Countries on the bank rail" value={o?.enabledCountries.length ? o.enabledCountries.join(", ") : "none"}
          tone={o && !o.enabledCountries.length ? "warn" : undefined} />
        <Stat label="Payouts waiting for a file" value={o ? Object.values(o.waiting).reduce((a, b) => a + b, 0) : 0}
          tone={o && Object.keys(o.waiting).length ? "warn" : "good"} />
        <Stat label="Payout accounts" value={o?.accounts.filter((a) => a.purpose === "payouts" && a.status === "active").length ?? 0} />
        <Stat label="Files created" value={o?.files.length ?? 0} />
      </div>
      {o && !o.enabledCountries.length && (
        <p className="text-sm text-muted-foreground">The bank rail is off. It is switched on per country with the BANK_RAIL_COUNTRIES setting (e.g. "ZA,BW") once the sponsor bank's account is open and a payouts account is added below.</p>
      )}

      <Section title="Waiting for a payment file">
        <DataTable rows={o ? Object.entries(o.waiting).map(([currency, count]) => ({ currency, count })) : undefined}
          loading={data.isLoading} error={data.error} rowKey={(r) => r.currency} empty="No bank payouts are waiting."
          columns={[
            { header: "Currency", cell: (r) => r.currency },
            { header: "Payouts", cell: (r) => r.count },
            { header: "", cell: (r) => <Button size="sm" disabled={busyCcy === r.currency} onClick={() => createFile(r.currency)}>Create payment file</Button> },
          ]} />
      </Section>

      <Section title="Payment files" actions={<div className="flex gap-2">
        <Button size="sm" variant="outline" onClick={() => setImporting("pain002")}>Import status report (pain.002)</Button>
        <Button size="sm" variant="outline" onClick={() => setImporting("camt053")}>Import statement (camt.053)</Button></div>}>
        <DataTable rows={o?.files} loading={data.isLoading} error={data.error} rowKey={(f) => f.id} empty="No payment files yet."
          columns={[
            { header: "Created", cell: (f) => when(f.createdAt) },
            { header: "Message ID", cell: (f) => <span className="font-mono text-xs">{f.messageId}</span> },
            { header: "Payouts", cell: (f) => f.payoutCount },
            { header: "Total", cell: (f) => `${f.currency} ${f.controlSum}` },
            { header: "Status", cell: (f) => <StatusBadge value={f.status} /> },
            { header: "Downloaded", cell: (f) => f.downloadedAt ? when(f.downloadedAt) : "not yet" },
            { header: "", cell: (f) => <Button size="sm" variant="outline" onClick={() => download(f)}>Download XML</Button> },
          ]} />
      </Section>

      <Section title="Imported bank files">
        <DataTable rows={o?.imports} loading={data.isLoading} error={data.error} rowKey={(i) => i.id} empty="Nothing imported yet."
          columns={[
            { header: "Imported", cell: (i) => when(i.createdAt) },
            { header: "Type", cell: (i) => i.kind === "pain002" ? "Status report" : "Statement" },
            { header: "Message ID", cell: (i) => <span className="font-mono text-xs">{i.messageId ?? "—"}</span> },
            { header: "Outcome", cell: (i) => <span className="text-xs">{outcomes(i.summary)}</span> },
            { header: "By", cell: (i) => i.importedBy },
          ]} />
      </Section>

      <Section title="BukkaPay's bank accounts" actions={<Button size="sm" onClick={() => setAdding(true)}>Add account</Button>}>
        <DataTable rows={o?.accounts} loading={data.isLoading} error={data.error} rowKey={(a) => a.id} empty="No bank accounts registered."
          columns={[
            { header: "Bank", cell: (a) => a.bank ?? "—" },
            { header: "Purpose", cell: (a) => a.purpose },
            { header: "Account", cell: (a) => <span className="font-mono text-xs">{a.accountName} · {a.accountNumber}</span> },
            { header: "Currency", cell: (a) => a.currency },
            { header: "Bank code", cell: (a) => a.bankBic ?? a.branchCode ?? "—" },
            { header: "Status", cell: (a) => <StatusBadge value={a.status} /> },
            { header: "", cell: (a) => <Button size="sm" variant="outline" onClick={() => action.mutate({ method: "patch", url: `/admin/bank-rail/accounts/${a.id}`,
              body: { status: a.status === "active" ? "inactive" : "active" }, success: "Account updated" })}>{a.status === "active" ? "Deactivate" : "Activate"}</Button> },
          ]} />
      </Section>

      <FormDialog open={adding} onOpenChange={setAdding} title="Add a bank account"
        description="An account BukkaPay holds at its sponsor bank. 'payouts' accounts pay bank payouts; statements of any account update proof of reserve."
        submitLabel="Add account" busy={action.isPending}
        fields={[
          { name: "custodianId", label: "Bank", type: "select", required: true,
            options: (custodians.data?.custodians ?? []).map((c) => ({ value: c.id, label: `${c.name} (${c.countryCode})` })) },
          { name: "purpose", label: "Purpose", type: "select", required: true,
            options: [{ value: "payouts", label: "Payouts" }, { value: "safeguarding", label: "Safeguarding (trust)" }, { value: "collections", label: "Collections" }] },
          { name: "currency", label: "Currency", required: true, placeholder: "ZAR" },
          { name: "accountName", label: "Account name", required: true },
          { name: "accountNumber", label: "Account number or IBAN", required: true },
          { name: "bankBic", label: "BIC (SWIFT)", placeholder: "Leave empty if you give a branch code" },
          { name: "branchCode", label: "Branch / clearing code" },
          { name: "countryCode", label: "Country", required: true, placeholder: "ZA" },
        ]}
        onSubmit={async (v) => { await action.mutateAsync({ url: "/admin/bank-rail/accounts", body: { ...v, currency: String(v.currency).toUpperCase(),
          countryCode: String(v.countryCode).toUpperCase() }, success: "Account added" }); setAdding(false) }} />

      {importing && (
        <div role="dialog" aria-label="Import bank file" className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={() => setImporting(null)}>
          <div className="w-full max-w-md rounded-lg bg-background p-5 space-y-3" onClick={(e) => e.stopPropagation()}>
            <p className="font-semibold">{importing === "pain002" ? "Import the bank's status report (pain.002 XML)" : "Import the bank's statement (camt.053 XML)"}</p>
            <p className="text-sm text-muted-foreground">Each file is applied once. Paid payouts settle; rejected or returned ones are refunded to the sender automatically.</p>
            <input aria-label="XML file" type="file" accept=".xml,application/xml,text/xml" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(importing, f) }} />
            <div className="flex justify-end"><Button variant="outline" onClick={() => setImporting(null)}>Close</Button></div>
          </div>
        </div>
      )}
    </Page>
  )
}
