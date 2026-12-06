import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Section, Stat, StatusBadge, errorMessage, money, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** FIC reporting (FICA s28 CTR, s29 STR/SAR): the aml_alerts register, decisions, goAML XML and filing. */

type Tx = { kind: string; reference: string; occurred_at?: string; amount?: string; currency?: string; direction?: string
  method?: string; country?: string; purpose?: string; agent_name?: string }
type Alert = {
  id: string; reference: string; reportType: string | null; source: string; rule: string | null; userId: string | null
  customerName?: string; customerEmail?: string; transactions: Tx[]; amount: string | null; currency: string | null
  awareAt: string; dueAt: string | null; status: string; indicators: string[]; reason: string | null; action: string | null
  dismissalReason: string | null; xmlSha256: string | null; ficReference: string | null; filedAt: string | null
  overdue?: boolean
}
type Listing = { alerts: Alert[]; counts: Record<string, number>; indicators: { code: string; label: string }[] }
type GoamlOut = { xml: string; sha256: string; errors: string[]; warnings: string[]; schemaChecked: boolean; ready: boolean; filename: string }

const KEY = ["fic-alerts"]

function download(name: string, body: BlobPart, type: string) {
  const url = URL.createObjectURL(new Blob([body], { type }))
  const a = document.createElement("a")
  a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

export default function FicReportsPage() {
  const [status, setStatus] = useState("active")
  const [type, setType] = useState("")
  const [q, setQ] = useState("")
  const { data, isLoading, error, refetch } = useApi<Listing>([...KEY, status, type, q], "/admin/compliance/aml-alerts",
    { status, report_type: type || undefined, q: q || undefined })
  const [selected, setSelected] = useState<Alert | null>(null)
  const c = data?.counts ?? {}

  return (
    <Page title="FIC reports (goAML)"
      subtitle="Cash threshold reports (CTR, cash in excess of R49 999.99 per transaction, within 3 days) and suspicious transaction / activity reports (STR / SAR, within 15 business days). Decide, generate the goAML file, upload it on the FIC portal, record the FIC's reference.">
      <div className="rounded-xl border border-amber-300 bg-amber-50 text-amber-900 p-3 text-sm dark:bg-amber-950 dark:text-amber-100">
        <b>Tipping-off is an offence (FICA s29).</b> Never tell the customer, or anyone without a need to know, that a report is being considered or was made.
      </div>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <Stat label="Open" value={(c.open ?? 0) + (c.reviewing ?? 0)} tone={(c.open ?? 0) + (c.reviewing ?? 0) ? "warn" : undefined} />
        <Stat label="Ready to file" value={c.ready ?? 0} />
        <Stat label="Overdue" value={data?.alerts.filter((a) => a.overdue).length ?? 0} tone={data?.alerts.some((a) => a.overdue) ? "bad" : "good"} />
        <Stat label="Filed" value={c.filed ?? 0} tone="good" />
        <Stat label="Dismissed" value={c.dismissed ?? 0} />
      </div>
      <div className="flex flex-wrap gap-2 items-center">
        {["active", "filed", "dismissed", ""].map((s) => (
          <Button key={s || "all"} size="sm" variant={status === s ? "default" : "outline"} onClick={() => setStatus(s)}>{s || "all"}</Button>
        ))}
        <select aria-label="Report type" className="h-9 rounded-md border bg-background px-2 text-sm" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">All types</option>{["CTR", "STR", "SAR", "TPR"].map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <input aria-label="Search" className="h-9 rounded-md border bg-background px-3 text-sm w-64" placeholder="Reference, FIC reference, customer"
          value={q} onChange={(e) => setQ(e.target.value)} />
        <NewAlert onCreated={() => refetch()} />
      </div>
      <DataTable rows={data?.alerts} loading={isLoading} error={error} rowKey={(a) => a.id} empty="No alerts in this view."
        onRowClick={(a) => setSelected(a)}
        columns={[
          { header: "Reference", cell: (a) => <span className="font-mono text-xs">{a.reference}</span> },
          { header: "Type", cell: (a) => a.reportType ?? <span className="text-muted-foreground">undecided</span> },
          { header: "Customer", cell: (a) => <div className="text-xs"><p className="font-semibold">{a.customerName ?? "—"}</p><p className="text-muted-foreground">{a.customerEmail}</p></div> },
          { header: "Amount", cell: (a) => a.amount ? money(a.amount, a.currency) : "—" },
          { header: "Why", cell: (a) => <span className="text-xs">{a.rule ?? a.source}</span> },
          { header: "Due", cell: (a) => a.dueAt ? <span className={a.overdue ? "text-red-600 font-semibold" : ""}>{when(a.dueAt)}</span> : "—" },
          { header: "Status", cell: (a) => <StatusBadge value={a.status} /> },
          { header: "FIC ref", cell: (a) => a.ficReference ?? "—" },
        ]} />
      {selected && <AlertDetail key={selected.id} id={selected.id} indicators={data?.indicators ?? []}
        onChanged={() => refetch()} onClose={() => setSelected(null)} />}
      <GoamlSettings />
    </Page>
  )
}

function NewAlert({ onCreated }: { onCreated: () => void }) {
  const { toast } = useToast()
  const [open, setOpen] = useState(false)
  const [userId, setUserId] = useState("")
  const [refs, setRefs] = useState("")
  const [reportType, setReportType] = useState("")
  if (!open) return <Button size="sm" onClick={() => setOpen(true)}>New alert</Button>
  const save = async () => {
    try {
      await api.post("/admin/compliance/aml-alerts", { userId: userId || null, reportType: reportType || null,
        references: refs.split(/[\s,]+/).filter(Boolean) })
      toast({ title: "Alert created" }); setOpen(false); setUserId(""); setRefs(""); onCreated()
    } catch (e) { toast({ title: "Not created", description: errorMessage(e), variant: "destructive" }) }
  }
  return (
    <div className="flex flex-wrap gap-2 items-center rounded-lg border p-2">
      <input aria-label="Customer id" className="h-9 rounded-md border bg-background px-2 text-sm w-72" placeholder="Customer id (UUID)" value={userId} onChange={(e) => setUserId(e.target.value)} />
      <input aria-label="Transaction references" className="h-9 rounded-md border bg-background px-2 text-sm w-72" placeholder="Transaction references (comma separated)" value={refs} onChange={(e) => setRefs(e.target.value)} />
      <select aria-label="New alert type" className="h-9 rounded-md border bg-background px-2 text-sm" value={reportType} onChange={(e) => setReportType(e.target.value)}>
        <option value="">Type later</option>{["STR", "SAR", "CTR"].map((t) => <option key={t}>{t}</option>)}
      </select>
      <Button size="sm" onClick={save}>Create</Button><Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
    </div>
  )
}

function AlertDetail({ id, indicators, onChanged, onClose }: { id: string; indicators: { code: string; label: string }[]; onChanged: () => void; onClose: () => void }) {
  const { toast } = useToast()
  const { data: a, refetch } = useApi<Alert>(["fic-alert", id], `/admin/compliance/aml-alerts/${id}`)
  const [form, setForm] = useState({ reportType: "", reason: "", action: "", indicators: [] as string[] })
  const [out, setOut] = useState<GoamlOut | null>(null)
  const [ficRef, setFicRef] = useState("")
  const [dismissal, setDismissal] = useState("")
  useEffect(() => {
    if (a) setForm({ reportType: a.reportType ?? "", reason: a.reason ?? "", action: a.action ?? "", indicators: a.indicators ?? [] })
  }, [a?.id, a?.status])
  if (!a) return null
  const locked = a.status === "filed" || a.status === "dismissed"
  const run = async (fn: () => Promise<unknown>, done: string) => {
    try { await fn(); toast({ title: done }); await refetch(); onChanged() }
    catch (e) { toast({ title: "Not done", description: errorMessage(e), variant: "destructive" }) }
  }
  const save = () => run(() => api.patch(`/admin/compliance/aml-alerts/${id}`, { reportType: form.reportType || null,
    reason: form.reason, action: form.action, indicators: form.indicators }), "Saved")
  const generate = () => run(async () => {
    const { data } = await api.post<GoamlOut>(`/admin/compliance/aml-alerts/${id}/goaml`)
    setOut(data)
  }, "goAML file generated")

  return (
    <Section title={`${a.reference} · ${a.reportType ?? "undecided"} · ${a.status}`}
      actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-2 text-sm">
          <p><b>Became aware:</b> {when(a.awareAt)} · <b>Due:</b> {a.dueAt ? when(a.dueAt) : "set when the type is chosen"}</p>
          <p className="font-semibold">Transactions</p>
          {a.transactions.length === 0 ? <p className="text-muted-foreground">None linked (a SAR reports activity without a completed transaction).</p> : (
            <table className="w-full text-xs border"><thead><tr className="bg-muted"><th className="p-1 text-left">Reference</th><th className="p-1">When</th><th className="p-1">Kind</th><th className="p-1 text-right">Amount</th></tr></thead>
              <tbody>{a.transactions.map((t) => (
                <tr key={t.reference} className="border-t"><td className="p-1 font-mono">{t.reference}</td><td className="p-1">{when(t.occurred_at)}</td>
                  <td className="p-1">{t.method ?? t.kind}{t.direction ? ` ${t.direction}` : ""}{t.country ? ` → ${t.country}` : ""}</td>
                  <td className="p-1 text-right">{t.amount ? money(t.amount, t.currency) : "—"}</td></tr>))}</tbody></table>)}
          {a.ficReference && <p><b>Filed:</b> {when(a.filedAt)} · FIC reference <span className="font-mono">{a.ficReference}</span></p>}
          {a.dismissalReason && <p><b>Dismissed:</b> {a.dismissalReason}</p>}
        </div>
        <div className="space-y-2">
          <label className="text-sm font-medium block">Report type
            <select aria-label="Report type for this alert" disabled={locked} className="mt-1 h-9 w-full rounded-md border bg-background px-2 text-sm" value={form.reportType}
              onChange={(e) => setForm({ ...form, reportType: e.target.value })}>
              <option value="">Undecided</option>
              <option value="CTR">CTR — cash threshold (s28)</option><option value="STR">STR — suspicious transaction (s29)</option>
              <option value="SAR">SAR — suspicious activity, no completed transaction (s29)</option><option value="TPR">TPR — terrorist property (s28A)</option>
            </select></label>
          <label className="text-sm font-medium block">Reason for reporting (required by the FIC)
            <textarea disabled={locked} className="mt-1 w-full min-h-[80px] rounded-md border bg-background p-2 text-sm" value={form.reason}
              onChange={(e) => setForm({ ...form, reason: e.target.value })} /></label>
          <label className="text-sm font-medium block">Action taken (required by the FIC)
            <textarea disabled={locked} className="mt-1 w-full min-h-[60px] rounded-md border bg-background p-2 text-sm" value={form.action}
              onChange={(e) => setForm({ ...form, action: e.target.value })} /></label>
          {indicators.length > 0 && (
            <fieldset className="text-sm"><legend className="font-medium">FIC indicators</legend>
              <div className="flex flex-wrap gap-2 mt-1">{indicators.map((i) => (
                <label key={i.code} className="flex items-center gap-1 text-xs border rounded px-2 py-1">
                  <input type="checkbox" disabled={locked} checked={form.indicators.includes(i.code)}
                    onChange={(e) => setForm({ ...form, indicators: e.target.checked ? [...form.indicators, i.code] : form.indicators.filter((x) => x !== i.code) })} />
                  {i.code} — {i.label}</label>))}</div></fieldset>)}
          {!locked && <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={save}>Save</Button>
            <Button size="sm" variant="outline" disabled={!a.reportType} onClick={generate}>Generate goAML XML</Button>
          </div>}
        </div>
      </div>
      {out && (
        <div className="mt-4 space-y-2 text-sm rounded-lg border p-3">
          <p><b>{out.ready ? "Ready to upload" : "Not ready"}</b> · {out.schemaChecked ? "checked against the FIC XSD" : "not checked against the FIC XSD"} · SHA-256 <span className="font-mono text-xs break-all">{out.sha256}</span></p>
          {out.errors.length > 0 && <ul className="list-disc pl-5 text-red-600">{out.errors.map((e) => <li key={e}>{e}</li>)}</ul>}
          {out.warnings.length > 0 && <ul className="list-disc pl-5 text-amber-700">{out.warnings.map((e) => <li key={e}>{e}</li>)}</ul>}
          <Button size="sm" variant={out.ready ? "default" : "outline"} onClick={() => download(out.ready ? out.filename : out.filename.replace(".xml", "-DRAFT.xml"), out.xml, "application/xml")}>
            Download {out.ready ? "XML" : "draft XML"}</Button>
        </div>
      )}
      {!locked && (
        <div className="mt-4 grid gap-3 md:grid-cols-2">
          <div className="rounded-lg border p-3 space-y-2">
            <p className="text-sm font-medium">Filed on the FIC portal</p>
            <input aria-label="FIC reference" className="h-9 w-full rounded-md border bg-background px-2 text-sm" placeholder="FIC report reference" value={ficRef} onChange={(e) => setFicRef(e.target.value)} />
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={!ficRef.trim() || a.status !== "ready"} onClick={() => run(() => api.post(`/admin/compliance/aml-alerts/${id}/filed`, { ficReference: ficRef, via: "xml" }), "Recorded as filed")}>Uploaded the XML</Button>
              <Button size="sm" variant="outline" disabled={!ficRef.trim()} onClick={() => run(() => api.post(`/admin/compliance/aml-alerts/${id}/filed`, { ficReference: ficRef, via: "web_form" }), "Recorded as filed")}>Filed via web form</Button>
            </div>
          </div>
          <div className="rounded-lg border p-3 space-y-2">
            <p className="text-sm font-medium">Not reportable</p>
            <textarea aria-label="Why this doesn't need reporting" className="w-full min-h-[60px] rounded-md border bg-background p-2 text-sm" placeholder="Why this doesn't need reporting (kept for the FICA record)"
              value={dismissal} onChange={(e) => setDismissal(e.target.value)} />
            <Button size="sm" variant="destructive" disabled={dismissal.trim().length < 10}
              onClick={() => run(() => api.post(`/admin/compliance/aml-alerts/${id}/dismiss`, { reason: dismissal }), "Dismissed")}>Dismiss</Button>
          </div>
        </div>
      )}
    </Section>
  )
}

type GoamlStatus = { values: any; xsdName: string | null; complete: boolean; missing: string[]; updatedAt: string | null }

function GoamlSettings() {
  const { toast } = useToast()
  const { data, refetch } = useApi<GoamlStatus>(["goaml-settings"], "/admin/compliance/goaml-settings")
  const [open, setOpen] = useState(false)
  const [text, setText] = useState("")
  useEffect(() => { if (data) setText(JSON.stringify(data.values, null, 2)) }, [data?.updatedAt, data ? 1 : 0])
  const save = async (body: Record<string, unknown>) => {
    try { await api.put("/admin/compliance/goaml-settings", body); toast({ title: "goAML settings saved" }); refetch() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  return (
    <Section title={`goAML settings ${data ? (data.complete ? "· complete" : `· ${data.missing.length} to fill in`) : ""}`}
      actions={<Button size="sm" variant="outline" onClick={() => setOpen(!open)}>{open ? "Hide" : "Edit"}</Button>}>
      <p className="text-sm text-muted-foreground">Reporting-entity id (FIC org id), reporting person, address and the FIC code lists come from your goAML registration;
        the XSD is the schema the FIC gives registered reporters (goAML portal, or the FIC contact centre on 012 641 6000). Every file is validated against it before it can be filed.
        XSD: <b>{data?.xsdName ?? "not uploaded"}</b>.</p>
      {data && !data.complete && <ul className="list-disc pl-5 text-sm text-amber-700">{data.missing.map((m) => <li key={m}>{m}</li>)}</ul>}
      {open && (
        <div className="space-y-2">
          <textarea aria-label="goAML settings (JSON)" className="w-full min-h-[320px] rounded-md border bg-background p-2 font-mono text-xs" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="flex flex-wrap gap-2 items-center">
            <Button size="sm" onClick={() => { try { save({ values: JSON.parse(text) }) } catch { toast({ title: "That isn't valid JSON", variant: "destructive" }) } }}>Save settings</Button>
            <label className="text-sm border rounded-md px-3 py-1.5 cursor-pointer">Upload FIC XSD
              <input type="file" accept=".xsd,.xml" className="hidden" onChange={async (e) => {
                const f = e.target.files?.[0]; if (f) save({ xsd: await f.text(), xsdName: f.name })
              }} /></label>
          </div>
        </div>
      )}
    </Section>
  )
}
