import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Section, errorMessage, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** Download 3 (FICA compliance pack) and Download 4 (POPIA audit register): ZIPs of CSVs + a summary PDF, each
 *  file fingerprinted (SHA-256) and recorded, then signed off by the Compliance / Information Officer. */

type Export = { id: string; kind: string; periodStart: string | null; periodEnd: string | null; files: Record<string, string>
  manifestSha256: string; totals: Record<string, any>; generatedBy: string; generatedAt: string
  signedOffBy: string | null; signedOffAt: string | null }

const iso = (d: Date) => d.toISOString().slice(0, 10)

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement("a")
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

export default function RegulatoryExportsPage() {
  const { toast } = useToast()
  const today = new Date()
  const [start, setStart] = useState(iso(new Date(today.getFullYear(), today.getMonth() - 1, 1)))
  const [end, setEnd] = useState(iso(new Date(today.getFullYear(), today.getMonth(), 0)))
  const [busy, setBusy] = useState("")
  const { data, isLoading, error, refetch } = useApi<Export[]>(["compliance-exports"], "/admin/compliance/exports")
  const [signing, setSigning] = useState<Export | null>(null)
  const [name, setName] = useState("")

  const generate = async (kind: "fica-pack" | "popia-register") => {
    setBusy(kind)
    try {
      const res = await api.post(`/admin/compliance/exports/${kind}`, { periodStart: start, periodEnd: end }, { responseType: "blob" })
      save(res.data as Blob, `bukkapay-${kind}-${start}-${end}.zip`)
      toast({ title: "Export downloaded", description: `Manifest SHA-256 ${String(res.headers["x-manifest-sha256"] ?? "").slice(0, 16)}…` })
      refetch()
    } catch (e: any) {
      let msg = errorMessage(e)
      if (e?.response?.data instanceof Blob) { try { msg = JSON.parse(await e.response.data.text()).error ?? msg } catch { /* keep */ } }
      toast({ title: "Export failed", description: msg, variant: "destructive" })
    } finally { setBusy("") }
  }
  const pdf = async (x: Export) => {
    try {
      const res = await api.get(`/admin/compliance/exports/${x.id}/summary.pdf`, { responseType: "blob" })
      save(res.data as Blob, `${x.kind}-${x.periodStart}-${x.periodEnd}-summary.pdf`)
    } catch (e) { toast({ title: "Couldn't download", description: errorMessage(e), variant: "destructive" }) }
  }
  const signOff = async () => {
    if (!signing) return
    try {
      await api.post(`/admin/compliance/exports/${signing.id}/sign-off`, { name, manifestSha256: signing.manifestSha256 })
      toast({ title: "Signed off" }); setSigning(null); setName(""); refetch()
    } catch (e) { toast({ title: "Not signed off", description: errorMessage(e), variant: "destructive" }) }
  }

  return (
    <Page title="Regulatory exports"
      subtitle="Evidence packs for the FIC, the SARB/regulators and the Information Regulator. Every file carries a SHA-256 fingerprint; the manifest is what the officer signs off.">
      <Section title="Period">
        <div className="flex flex-wrap gap-3 items-end">
          <label className="text-sm">From<input aria-label="Period start" type="date" className="block h-9 rounded-md border bg-background px-2" value={start} onChange={(e) => setStart(e.target.value)} /></label>
          <label className="text-sm">To<input aria-label="Period end" type="date" className="block h-9 rounded-md border bg-background px-2" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        </div>
      </Section>
      <div className="grid gap-4 md:grid-cols-2">
        <Section title="FICA compliance pack">
          <ul className="list-disc pl-5 text-sm text-muted-foreground">
            <li>cross_border_transactions.csv — originator, beneficiary, corridor, amounts, FX, purpose code</li>
            <li>internal_ledger_reconciliation.csv — client-money ledger per day, and wallets vs ledger now</li>
            <li>aml_str_ctr_register.csv — every flagged transaction, decision and FIC filing reference</li>
            <li>compliance_attestation_summary.pdf — totals, SHA-256 of each file, Compliance Officer sign-off</li>
          </ul>
          <Button className="mt-3" disabled={!!busy} onClick={() => generate("fica-pack")}>{busy === "fica-pack" ? "Preparing…" : "Download FICA pack"}</Button>
        </Section>
        <Section title="POPIA audit register">
          <ul className="list-disc pl-5 text-sm text-muted-foreground">
            <li>consent_log.csv — terms/privacy and identity-verification consents</li>
            <li>cross_border_disclosures.csv — s72 partners, countries, grounds, agreements</li>
            <li>dsar_log.csv, incident_log.csv, kyc_access_log.csv</li>
            <li>popia_register_summary.pdf — totals, hashes, Information Officer sign-off</li>
          </ul>
          <Button className="mt-3" disabled={!!busy} onClick={() => generate("popia-register")}>{busy === "popia-register" ? "Preparing…" : "Download POPIA register"}</Button>
        </Section>
      </div>
      <Section title="Export history">
        <DataTable rows={data?.filter((x) => x.kind !== "goaml_xml")} loading={isLoading} error={error} rowKey={(x) => x.id} empty="No exports yet."
          columns={[
            { header: "Pack", cell: (x) => x.kind === "fica_pack" ? "FICA pack" : "POPIA register" },
            { header: "Period", cell: (x) => `${x.periodStart} → ${x.periodEnd}` },
            { header: "Generated", cell: (x) => <span className="text-xs">{when(x.generatedAt)}<br />{x.totals?.generatedByName ?? x.generatedBy}</span> },
            { header: "Manifest SHA-256", cell: (x) => <span className="font-mono text-[11px] break-all">{x.manifestSha256}</span> },
            { header: "Sign-off", cell: (x) => x.signedOffAt ? <span className="text-xs">{x.signedOffBy}<br />{when(x.signedOffAt)}</span>
              : <Button size="sm" variant="outline" onClick={() => setSigning(x)}>Sign off</Button> },
            { header: "", cell: (x) => <Button size="sm" variant="ghost" onClick={() => pdf(x)}>Summary PDF</Button> },
          ]} />
      </Section>
      {signing && (
        <Section title="Sign off this export" actions={<Button size="sm" variant="ghost" onClick={() => setSigning(null)}>Cancel</Button>}>
          <p className="text-sm">You confirm you reviewed the files whose fingerprints make up manifest <span className="font-mono text-xs break-all">{signing.manifestSha256}</span>
            {" "}(check with <span className="font-mono">sha256sum -c SHA256SUMS.txt</span>). The sign-off is permanent.</p>
          <div className="flex flex-wrap gap-2 items-center mt-2">
            <input aria-label="Your full name" className="h-9 rounded-md border bg-background px-2 text-sm w-72" placeholder="Your full name" value={name} onChange={(e) => setName(e.target.value)} />
            <Button size="sm" disabled={name.trim().length < 3} onClick={signOff}>Sign off</Button>
          </div>
        </Section>
      )}
    </Page>
  )
}
