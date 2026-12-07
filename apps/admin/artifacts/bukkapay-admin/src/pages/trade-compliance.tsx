import { useState } from "react"
import { Link } from "wouter"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Section, Stat, StatusBadge, errorMessage, money, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** Compliance Center: trade payments and the Priority Compliance Review queue (PENDING_EDD_REVIEW), customer and
 *  business tiers with pre-approved corporate limits, BoP categories, and the regulator downloads. */

type Doc = { id: string; kind: string | null; reference: string | null; status: string; dueAt: string | null; hasFile: boolean; sha256: string | null }
type TradePayment = {
  id: string; reference: string; kind: string; settlement: string; status: string; amount: string; currency: string; amountZar: string
  corridor: string | null; bopCode: string | null; invoiceRef: string | null; originator: any; beneficiary: any; route: string | null
  routeReasons: string[]; requiredDocuments: string[]; amlFlagStatus: string; allowance: string | null; reviewedBy: string | null
  reviewedAt: string | null; reviewNote: string | null; customsStatus: string | null; customsDueAt: string | null
  escrowStatus: string | null; createdAt: string; documents: Doc[]; events?: { event: string; actor: string; at: string; details: any }[]
}
type Subject = { id: string; subjectType: string; name: string; email: string | null; tier: number; riskRating: string
  screeningStatus: string; preApprovedTradeLimitZar: string | null; monthlyTradeLimitZar: string | null; annualSdaUsedZar: string }
type Bop = { code: string; description: string; direction: string; advanceImport: boolean; verified: boolean; active: boolean }

const iso = (d: Date) => d.toISOString().slice(0, 10)
const STATUSES = ["pending_edd_review", "pending_documents", "approved", "held_in_escrow", "released_on_milestone", "completed", "rejected", "failed", "cancelled"]

async function saveBlob(path: string, body: unknown, fallback: string, toast: any) {
  try {
    const res = body === undefined ? await api.post(path, undefined, { responseType: "blob" }) : await api.post(path, body, { responseType: "blob" })
    const name = /filename="([^"]+)"/.exec(String(res.headers["content-disposition"] ?? ""))?.[1] ?? fallback
    const url = URL.createObjectURL(res.data as Blob)
    const a = document.createElement("a"); a.href = url; a.download = name; a.click()
    setTimeout(() => URL.revokeObjectURL(url), 2000)
    toast({ title: "Downloaded", description: `${name} · SHA-256 ${String(res.headers["x-manifest-sha256"] ?? "").slice(0, 16)}…` })
  } catch (e: any) {
    let msg = errorMessage(e)
    if (e?.response?.data instanceof Blob) { try { msg = JSON.parse(await e.response.data.text()).error ?? msg } catch { /* keep */ } }
    toast({ title: "Download failed", description: msg, variant: "destructive" })
  }
}

export default function TradeCompliancePage() {
  const { toast } = useToast()
  const today = new Date()
  const [f, setF] = useState({ start: iso(new Date(today.getFullYear(), today.getMonth(), 1)), end: iso(today), corridor: "", bopCode: "", risk: "", status: "pending_edd_review" })
  const [tab, setTab] = useState<"queue" | "subjects" | "bop">("queue")
  const set = (k: string, v: string) => setF((p) => ({ ...p, [k]: v }))
  const trades = useApi<TradePayment[]>(["trade-payments", f], "/admin/compliance/trade-payments",
    { status: f.status || undefined, corridor: f.corridor || undefined, bop_code: f.bopCode || undefined, period_start: f.start, period_end: f.end })
  const queue = useApi<TradePayment[]>(["trade-queue"], "/admin/compliance/trade-payments", { status: "pending_edd_review" })
  const [open, setOpen] = useState<string | null>(null)

  return (
    <Page title="Compliance Center"
      subtitle="Trade payments are never hard-blocked: high-value, over-limit, first-time and flagged payments wait here for a decision. Tier 3 businesses trade instantly within their pre-approved limits.">
      <Section title="Filters">
        <div className="flex flex-wrap gap-3 items-end text-sm">
          <label>From<input aria-label="From" type="date" className="block h-9 rounded-md border bg-background px-2" value={f.start} onChange={(e) => set("start", e.target.value)} /></label>
          <label>To<input aria-label="To" type="date" className="block h-9 rounded-md border bg-background px-2" value={f.end} onChange={(e) => set("end", e.target.value)} /></label>
          <label>Corridor<input aria-label="Corridor" placeholder="ZA-NG" className="block h-9 w-24 rounded-md border bg-background px-2" value={f.corridor} onChange={(e) => set("corridor", e.target.value.toUpperCase())} /></label>
          <label>BoP code<input aria-label="BoP code" className="block h-9 w-24 rounded-md border bg-background px-2" value={f.bopCode} onChange={(e) => set("bopCode", e.target.value)} /></label>
          <label>Risk<select aria-label="Risk tier" className="block h-9 rounded-md border bg-background px-2" value={f.risk} onChange={(e) => set("risk", e.target.value)}>
            <option value="">Any</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
          <label>Trade status<select aria-label="Trade status" className="block h-9 rounded-md border bg-background px-2" value={f.status} onChange={(e) => set("status", e.target.value)}>
            <option value="">Any</option>{STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}</select></label>
        </div>
      </Section>

      <Section title="Regulator downloads">
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => saveBlob("/admin/compliance/exports/rmcp", undefined, "RMCP.pdf", toast)}>1 · FICA RMCP (PDF)</Button>
          <Button variant="outline" onClick={() => saveBlob("/admin/compliance/exports/popia-paia-pack", undefined, "POPIA_PAIA.pdf", toast)}>2 · POPIA & PAIA pack (PDF)</Button>
          <Button onClick={() => saveBlob("/admin/compliance/exports/audit-bundle", { periodStart: f.start, periodEnd: f.end, corridor: f.corridor || null,
            bopCode: f.bopCode || null, riskRating: f.risk || null, tradeStatus: f.status || null }, "audit-bundle.zip", toast)}>3 · FIC / SARB / bank audit bundle (ZIP)</Button>
          <Link href="/fic-reports"><Button variant="outline">4 · goAML XML (FIC reports)</Button></Link>
          <Link href="/regulatory-exports"><Button variant="outline">5 · POPIA audit register</Button></Link>
        </div>
        <p className="text-xs text-muted-foreground mt-2">The audit bundle uses the period and filters above. Each download is recorded with its SHA-256; sign bundles off under Regulatory Exports. The RMCP is a draft from the live configuration and needs board approval.</p>
      </Section>

      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Waiting for review" value={queue.data?.length ?? 0} tone={queue.data?.length ? "warn" : "good"} />
        <Stat label="In this view" value={trades.data?.length ?? 0} />
        <Stat label="Customs docs overdue" value={trades.data?.filter((t) => t.customsStatus === "overdue").length ?? 0} tone="bad" />
        <Stat label="AML flagged" value={trades.data?.filter((t) => t.amlFlagStatus !== "clear").length ?? 0} />
      </div>

      <div className="flex gap-2">
        <Button size="sm" variant={tab === "queue" ? "default" : "outline"} onClick={() => setTab("queue")}>Trade payments</Button>
        <Button size="sm" variant={tab === "subjects" ? "default" : "outline"} onClick={() => setTab("subjects")}>Customers & businesses</Button>
        <Button size="sm" variant={tab === "bop" ? "default" : "outline"} onClick={() => setTab("bop")}>BoP categories</Button>
      </div>

      {tab === "queue" && (
        <>
          <DataTable rows={trades.data} loading={trades.isLoading} error={trades.error} rowKey={(t) => t.id} empty="No trade payments match."
            onRowClick={(t) => setOpen(t.id)}
            columns={[
              { header: "Reference", cell: (t) => <span className="font-mono text-xs">{t.reference}</span> },
              { header: "Payer → beneficiary", cell: (t) => <span className="text-xs">{t.originator?.name} → {t.beneficiary?.name}</span> },
              { header: "Amount", cell: (t) => <span className="text-xs">{money(t.amount, t.currency)}<br />ZAR {Number(t.amountZar).toLocaleString()}</span> },
              { header: "Corridor / BoP", cell: (t) => <span className="text-xs">{t.corridor} {t.bopCode ?? ""}</span> },
              { header: "Why", cell: (t) => <span className="text-xs">{t.routeReasons.join("; ") || "—"}</span> },
              { header: "Status", cell: (t) => <StatusBadge value={t.status} /> },
              { header: "Customs", cell: (t) => t.customsStatus ? <StatusBadge value={t.customsStatus} /> : "—" },
            ]} />
          {open && <TradeDetail key={open} id={open} onDone={() => { trades.refetch(); queue.refetch() }} onClose={() => setOpen(null)} />}
        </>
      )}
      {tab === "subjects" && <Subjects risk={f.risk} />}
      {tab === "bop" && <BopCodes />}
    </Page>
  )
}

function TradeDetail({ id, onDone, onClose }: { id: string; onDone: () => void; onClose: () => void }) {
  const { toast } = useToast()
  const { data: t, refetch } = useApi<TradePayment>(["trade-payment", id], `/admin/compliance/trade-payments/${id}`)
  const [note, setNote] = useState("")
  if (!t) return null
  const decide = async (decision: "approve" | "reject") => {
    try { await api.post(`/admin/compliance/trade-payments/${id}/decision`, { decision, note }); toast({ title: decision === "approve" ? "Approved" : "Rejected" }); setNote(""); refetch(); onDone() }
    catch (e) { toast({ title: "Not recorded", description: errorMessage(e), variant: "destructive" }) }
  }
  const open = async (docId: string) => {
    try { const { data } = await api.post(`/admin/compliance/trade-documents/${docId}/view`); window.open(data.url, "_blank", "noopener") }
    catch (e) { toast({ title: "Couldn't open", description: errorMessage(e), variant: "destructive" }) }
  }
  const verify = async (docId: string, status: "verified" | "rejected") => {
    try { await api.post(`/admin/compliance/trade-documents/${docId}/review`, { status, note: status === "rejected" ? "Not acceptable — please upload a clear, complete copy" : null }); refetch() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  return (
    <Section title={`${t.reference} · ${t.kind.replace("_", "-")} · ${t.status}`} actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      <div className="grid gap-4 lg:grid-cols-2 text-sm">
        <div className="space-y-1">
          <p><b>Originator:</b> {t.originator?.name} ({t.originator?.type}) · wallet {t.originator?.wallet_id} {t.originator?.registration ? `· reg ${t.originator.registration}` : ""}</p>
          <p><b>Beneficiary:</b> {t.beneficiary?.name} · {t.beneficiary?.country} {t.beneficiary?.institution ? `· ${t.beneficiary.institution}` : ""} {t.beneficiary?.account ? `· ${t.beneficiary.account}` : ""}</p>
          <p><b>Amount:</b> {money(t.amount, t.currency)} (ZAR {Number(t.amountZar).toLocaleString()}) · {t.settlement}{t.escrowStatus ? ` · ${t.escrowStatus}` : ""}</p>
          <p><b>Corridor / BoP:</b> {t.corridor} · {t.bopCode ?? "—"} · invoice {t.invoiceRef ?? "—"} {t.allowance ? `· SARB ${t.allowance.toUpperCase()}` : ""}</p>
          <p><b>Routing:</b> {t.route ?? "—"} — {t.routeReasons.join("; ") || "within limits"} · AML {t.amlFlagStatus}</p>
          {t.customsStatus && <p><b>Customs documents:</b> {t.customsStatus}{t.customsDueAt ? `, due ${when(t.customsDueAt)}` : ""}</p>}
          {t.reviewedAt && <p><b>Reviewed:</b> {t.reviewedBy} on {when(t.reviewedAt)} — {t.reviewNote}</p>}
          <p className="font-semibold mt-2">Documents</p>
          <ul className="space-y-1">{t.documents.map((d) => (
            <li key={d.id} className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-medium">{d.kind ?? "unclassified"}</span>{d.reference && <span className="font-mono">{d.reference}</span>}
              <StatusBadge value={d.status} />{d.dueAt && <span>due {when(d.dueAt)}</span>}
              {d.hasFile && <Button size="sm" variant="outline" onClick={() => open(d.id)}>Open</Button>}
              {d.hasFile && d.status !== "verified" && <Button size="sm" variant="ghost" onClick={() => verify(d.id, "verified")}>Verify</Button>}
              {d.hasFile && d.status !== "rejected" && <Button size="sm" variant="ghost" onClick={() => verify(d.id, "rejected")}>Reject</Button>}
            </li>))}</ul>
        </div>
        <div className="space-y-2">
          {t.status === "pending_edd_review" ? (
            <>
              <p className="font-semibold">Priority compliance review</p>
              <textarea aria-label="Decision reasons" className="w-full min-h-[100px] rounded-md border bg-background p-2" placeholder="Reasons for the decision (kept permanently, with the documents reviewed)"
                value={note} onChange={(e) => setNote(e.target.value)} />
              <div className="flex gap-2">
                <Button disabled={note.trim().length < 10} onClick={() => decide("approve")}>Approve and pay</Button>
                <Button variant="destructive" disabled={note.trim().length < 10} onClick={() => decide("reject")}>Reject</Button>
              </div>
            </>
          ) : <p className="text-muted-foreground">No decision needed in this state.</p>}
          <p className="font-semibold mt-3">History</p>
          <ul className="text-xs space-y-1">{(t.events ?? []).map((e, i) => <li key={i}>{when(e.at)} · <b>{e.event}</b> · {e.actor}</li>)}</ul>
        </div>
      </div>
    </Section>
  )
}

function Subjects({ risk }: { risk: string }) {
  const [tier, setTier] = useState("")
  const { data, isLoading, error, refetch } = useApi<Subject[]>(["compliance-subjects", tier, risk], "/admin/compliance/subjects",
    { tier: tier === "" ? undefined : tier, risk: risk || undefined })
  const [open, setOpen] = useState<string | null>(null)
  return (
    <>
      <div className="flex gap-2">{["", "0", "1", "2", "3"].map((t) => (
        <Button key={t || "all"} size="sm" variant={tier === t ? "default" : "outline"} onClick={() => setTier(t)}>{t === "" ? "All tiers" : `Tier ${t}`}</Button>))}</div>
      <DataTable rows={data} loading={isLoading} error={error} rowKey={(s) => s.id} empty="No records." onRowClick={(s) => setOpen(s.id)}
        columns={[
          { header: "Name", cell: (s) => <span className="text-xs"><b>{s.name}</b><br />{s.subjectType}{s.email ? ` · ${s.email}` : ""}</span> },
          { header: "Tier", cell: (s) => s.tier },
          { header: "Risk", cell: (s) => <StatusBadge value={s.riskRating} /> },
          { header: "Screening", cell: (s) => <StatusBadge value={s.screeningStatus} /> },
          { header: "Pre-approved / month (ZAR)", cell: (s) => s.preApprovedTradeLimitZar ? `${Number(s.preApprovedTradeLimitZar).toLocaleString()} / ${s.monthlyTradeLimitZar ? Number(s.monthlyTradeLimitZar).toLocaleString() : "—"}` : "—" },
          { header: "SDA used", cell: (s) => Number(s.annualSdaUsedZar).toLocaleString() },
        ]} />
      {open && <SubjectDetail key={open} id={open} onChanged={() => refetch()} onClose={() => setOpen(null)} />}
    </>
  )
}

function SubjectDetail({ id, onChanged, onClose }: { id: string; onChanged: () => void; onClose: () => void }) {
  const { toast } = useToast()
  const { data: s, refetch } = useApi<any>(["compliance-subject", id], `/admin/compliance/subjects/${id}`)
  const [limit, setLimit] = useState(""); const [monthly, setMonthly] = useState("")
  const [risk, setRisk] = useState(""); const [reason, setReason] = useState("")
  if (!s) return null
  const patch = async (body: Record<string, unknown>, ok: string) => {
    try { await api.patch(`/admin/compliance/subjects/${id}`, body); toast({ title: ok }); refetch(); onChanged() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  const owner = async (oid: string, body: Record<string, unknown>) => {
    try { await api.post(`/admin/compliance/beneficial-owners/${oid}/verify`, body); refetch(); onChanged() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  const check = (label: string, done: boolean, submitted: boolean, key: string) => (
    <li className="flex items-center gap-2">{done ? "✅" : submitted ? "🕒" : "—"} {label}
      {submitted && <Button size="sm" variant="ghost" onClick={() => patch({ [key]: !done }, done ? "Unverified" : "Verified")}>{done ? "Unverify" : "Verify"}</Button>}</li>)
  return (
    <Section title={`Tier ${s.tier} · ${s.subjectType} · risk ${s.riskRating}`} actions={<Button size="sm" variant="ghost" onClick={onClose}>Close</Button>}>
      <div className="grid gap-4 lg:grid-cols-2 text-sm">
        <div>
          <p className="font-semibold">Evidence</p>
          <ul className="space-y-1">
            <li>Identity: {s.idVerificationStatus} · liveness: {s.livenessStatus} · screening: {s.screeningStatus}</li>
            {s.subjectType === "user" ? <>
              {check(`Address${s.residentialAddress ? `: ${s.residentialAddress}` : ""}`, s.addressVerified, s.addressSubmitted, "verifyAddress")}
              {check(`Source of funds${s.sourceOfFunds ? `: ${s.sourceOfFunds}` : ""}`, s.sourceOfFundsVerified, s.sourceOfFundsSubmitted, "verifySourceOfFunds")}
              {check("SARS Tax Compliance Status PIN", s.tcsPinVerified, s.tcsPinSubmitted, "verifyTcsPin")}
              <li>SARB allowances this year: SDA R{Number(s.annualSdaUsedZar).toLocaleString()} / R{Number(s.sdaLimitZar).toLocaleString()} · FIA R{Number(s.annualFiaUsedZar).toLocaleString()} / R{Number(s.fiaLimitZar).toLocaleString()}</li>
            </> : <>
              {check(`CIPC ${s.cipcRegistrationNumber ?? ""}`, s.cipcVerified, !!s.cipcRegistrationNumber, "verifyCipc")}
              <li>SARS tax {s.sarsTaxNumber ?? "—"} · importer/exporter code {s.sarsCustomsCode ?? "—"} · bank proof {s.bankProofProvided ? "yes" : "no"}</li>
            </>}
          </ul>
          {s.nextTierNeeds?.length > 0 && <><p className="font-semibold mt-2">Still needed</p><ul className="list-disc pl-5">{s.nextTierNeeds.map((n: string) => <li key={n}>{n}</li>)}</ul></>}
          {s.beneficialOwners && <>
            <p className="font-semibold mt-2">Beneficial owners</p>
            <ul className="space-y-1">{s.beneficialOwners.map((b: any) => (
              <li key={b.id} className="flex flex-wrap items-center gap-2 text-xs">
                <b>{b.fullName}</b> {b.ownershipPercent}% · {b.idType} {b.idNumber} · {b.isPep ? "PEP · " : ""}<StatusBadge value={b.screeningStatus} />{b.verifiedAt ? " · verified" : ""}
                <Button size="sm" variant="ghost" onClick={() => owner(b.id, { screeningStatus: "clear", verified: true })}>Verify · clear</Button>
                <Button size="sm" variant="ghost" onClick={() => owner(b.id, { screeningStatus: "potential_match" })}>Potential match</Button>
                <Button size="sm" variant="ghost" onClick={() => owner(b.id, { isPep: !b.isPep })}>{b.isPep ? "Not PEP" : "PEP"}</Button>
              </li>))}</ul></>}
        </div>
        <div className="space-y-3">
          {s.tier === 3 && <div className="rounded-lg border p-3 space-y-2">
            <p className="font-semibold">Pre-approved corporate trade limits (ZAR)</p>
            <p className="text-xs text-muted-foreground">Now: {s.preApprovedTradeLimitZar ?? "none"} per trade · {s.monthlyTradeLimitZar ?? "none"} a month{s.limitsSetBy ? ` · set ${when(s.limitsSetAt)}` : ""}</p>
            <div className="flex flex-wrap gap-2">
              <input aria-label="Per-trade limit" className="h-9 w-40 rounded-md border bg-background px-2" placeholder="Per trade" value={limit} onChange={(e) => setLimit(e.target.value)} />
              <input aria-label="Monthly limit" className="h-9 w-40 rounded-md border bg-background px-2" placeholder="Per month" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
              <Button size="sm" disabled={!limit} onClick={() => patch({ preApprovedTradeLimitZar: limit, monthlyTradeLimitZar: monthly || null }, "Limits saved")}>Save limits</Button>
            </div>
          </div>}
          <div className="rounded-lg border p-3 space-y-2">
            <p className="font-semibold">Risk rating</p>
            <div className="flex flex-wrap gap-2">
              <select aria-label="Risk rating" className="h-9 rounded-md border bg-background px-2" value={risk} onChange={(e) => setRisk(e.target.value)}>
                <option value="">Choose</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select>
              <input aria-label="Risk reason" className="h-9 flex-1 rounded-md border bg-background px-2" placeholder="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
              <Button size="sm" disabled={!risk || !reason.trim()} onClick={() => patch({ riskRating: risk, riskReason: reason }, "Risk rating saved")}>Save</Button>
            </div>
            {s.riskReason && <p className="text-xs text-muted-foreground">Current reason: {s.riskReason}</p>}
          </div>
        </div>
      </div>
    </Section>
  )
}

function BopCodes() {
  const { toast } = useToast()
  const { data, isLoading, error, refetch } = useApi<Bop[]>(["bop-codes"], "/admin/compliance/bop-codes")
  const [form, setForm] = useState({ code: "", description: "", direction: "outward", advanceImport: false })
  const save = async (body: Record<string, unknown>) => {
    try { await api.put("/admin/compliance/bop-codes", body); toast({ title: "Saved" }); refetch() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  return (
    <Section title="SARB BoP categories">
      <p className="text-sm text-muted-foreground">Enter categories exactly as in your Authorised Dealer's BoP reporting manual. Customers can choose a category only once it is verified. "Advance import" starts the customs-document tracker.</p>
      <div className="flex flex-wrap gap-2 items-center">
        <input aria-label="BoP code" className="h-9 w-24 rounded-md border bg-background px-2" placeholder="Code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} />
        <input aria-label="BoP description" className="h-9 flex-1 min-w-[240px] rounded-md border bg-background px-2" placeholder="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        <select aria-label="Direction" className="h-9 rounded-md border bg-background px-2" value={form.direction} onChange={(e) => setForm({ ...form, direction: e.target.value })}>
          <option value="outward">Outward</option><option value="inward">Inward</option></select>
        <label className="text-sm flex items-center gap-1"><input type="checkbox" checked={form.advanceImport} onChange={(e) => setForm({ ...form, advanceImport: e.target.checked })} /> Advance import</label>
        <Button size="sm" disabled={!form.code || !form.description} onClick={() => save({ ...form, verified: false })}>Add</Button>
      </div>
      <DataTable rows={data} loading={isLoading} error={error} rowKey={(b) => b.code} empty="No categories."
        columns={[
          { header: "Code", cell: (b) => <span className="font-mono">{b.code}</span> },
          { header: "Description", cell: (b) => b.description },
          { header: "Direction", cell: (b) => b.direction },
          { header: "Advance import", cell: (b) => (b.advanceImport ? "yes" : "no") },
          { header: "Verified", cell: (b) => (b.verified ? "yes" : "no") },
          { header: "", cell: (b) => <Button size="sm" variant="outline" onClick={() => save({ ...b, verified: !b.verified })}>{b.verified ? "Unverify" : "Verify"}</Button> },
        ]} />
    </Section>
  )
}
