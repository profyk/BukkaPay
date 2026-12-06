import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, StatusBadge, errorMessage, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** POPIA accountability: data subject requests (s23–s25, 30 days), security compromises (s22) and the
 *  cross-border partner register (s72). Exported with the POPIA audit register (Regulatory exports). */

type Dsar = { id: string; reference: string; requesterName: string; requesterContact: string; kind: string; channel: string
  receivedAt: string; identityVerifiedAt: string | null; dueAt: string; status: string; outcome: string | null
  refusalGround: string | null; respondedAt: string | null; overdue: boolean }
type Incident = { id: string; reference: string; title: string; severity: string; status: string; detectedAt: string
  affectedCount: number | null; regulatorNotifiedAt: string | null; subjectsNotifiedAt: string | null; closedAt: string | null }
type Partner = { id: string; name: string; role: string; countries: string[]; dataCategories: string[]; purpose: string
  s72Ground: string; agreementReference: string | null; lastReviewedOn: string | null; status: string }
type Lists = { dsars: Dsar[]; incidents: Incident[]; partners: Partner[] }

const GROUNDS = [
  { value: "binding_agreement", label: "Binding agreement / corporate rules (s72(1)(a))" },
  { value: "adequate_law", label: "Recipient country's law gives adequate protection (s72(1)(a))" },
  { value: "consent", label: "Data subject consents (s72(1)(b))" },
  { value: "contract_with_subject", label: "Needed for a contract with the data subject (s72(1)(c))" },
  { value: "contract_in_interest", label: "Contract in the data subject's interest (s72(1)(d))" },
  { value: "benefit_of_subject", label: "For the data subject's benefit (s72(1)(e))" },
  { value: "to_be_confirmed", label: "To be confirmed" },
]

export default function PopiaRegisterPage() {
  const { toast } = useToast()
  const [tab, setTab] = useState<"dsars" | "incidents" | "partners">("dsars")
  const { data, isLoading, error, refetch } = useApi<Lists>(["popia"], "/admin/compliance/popia")
  const [dialog, setDialog] = useState<null | { kind: string; item?: any }>(null)
  const call = async (fn: () => Promise<unknown>, ok: string) => {
    try { await fn(); toast({ title: ok }); setDialog(null); refetch() }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  const list = (v: string) => String(v || "").split(",").map((s) => s.trim()).filter(Boolean)

  return (
    <Page title="POPIA register" subtitle="Requests from data subjects, security compromises and every partner that receives personal information outside South Africa.">
      <div className="flex gap-2">
        {(["dsars", "incidents", "partners"] as const).map((t) => (
          <Button key={t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => setTab(t)}>
            {t === "dsars" ? "Data subject requests" : t === "incidents" ? "Security compromises" : "Cross-border partners (s72)"}</Button>))}
      </div>

      {tab === "dsars" && (
        <Section title="Data subject requests — answer within 30 days" actions={<Button size="sm" onClick={() => setDialog({ kind: "dsar-new" })}>Log a request</Button>}>
          <DataTable rows={data?.dsars} loading={isLoading} error={error} rowKey={(d) => d.id} empty="No requests logged."
            columns={[
              { header: "Reference", cell: (d) => <span className="font-mono text-xs">{d.reference}</span> },
              { header: "Requester", cell: (d) => <span className="text-xs">{d.requesterName}<br />{d.requesterContact}</span> },
              { header: "Type", cell: (d) => d.kind },
              { header: "Received", cell: (d) => when(d.receivedAt) },
              { header: "Due", cell: (d) => <span className={d.overdue ? "text-red-600 font-semibold" : ""}>{when(d.dueAt)}</span> },
              { header: "ID checked", cell: (d) => d.identityVerifiedAt ? when(d.identityVerifiedAt) : "—" },
              { header: "Status", cell: (d) => <StatusBadge value={d.status} /> },
              { header: "", cell: (d) => <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "dsar", item: d })}>Update</Button> },
            ]} />
        </Section>
      )}

      {tab === "incidents" && (
        <Section title="Security compromises — notify the Information Regulator and the people affected as soon as reasonably possible"
          actions={<Button size="sm" onClick={() => setDialog({ kind: "incident-new" })}>Report an incident</Button>}>
          <DataTable rows={data?.incidents} loading={isLoading} error={error} rowKey={(i) => i.id} empty="No incidents recorded."
            columns={[
              { header: "Reference", cell: (i) => <span className="font-mono text-xs">{i.reference}</span> },
              { header: "Incident", cell: (i) => i.title },
              { header: "Severity", cell: (i) => <StatusBadge value={i.severity} /> },
              { header: "Detected", cell: (i) => when(i.detectedAt) },
              { header: "Affected", cell: (i) => i.affectedCount ?? "—" },
              { header: "Regulator told", cell: (i) => i.regulatorNotifiedAt ? when(i.regulatorNotifiedAt) : "—" },
              { header: "Status", cell: (i) => <StatusBadge value={i.status} /> },
              { header: "", cell: (i) => i.status !== "closed" && <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "incident", item: i })}>Update</Button> },
            ]} />
        </Section>
      )}

      {tab === "partners" && (
        <Section title="Cross-border partners" actions={<Button size="sm" onClick={() => setDialog({ kind: "partner-new" })}>Add partner</Button>}>
          <DataTable rows={data?.partners} loading={isLoading} error={error} rowKey={(p) => p.id} empty="No partners recorded."
            columns={[
              { header: "Partner", cell: (p) => <span className="font-semibold">{p.name}</span> },
              { header: "Data", cell: (p) => <span className="text-xs">{p.dataCategories.join(", ")}</span> },
              { header: "Countries", cell: (p) => p.countries.join(", ") || "—" },
              { header: "s72 ground", cell: (p) => GROUNDS.find((g) => g.value === p.s72Ground)?.label ?? p.s72Ground },
              { header: "Agreement", cell: (p) => p.agreementReference ?? "—" },
              { header: "Status", cell: (p) => <StatusBadge value={p.status} /> },
              { header: "", cell: (p) => <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "partner", item: p })}>Edit</Button> },
            ]} />
        </Section>
      )}

      <FormDialog open={dialog?.kind === "dsar-new"} onOpenChange={(o) => !o && setDialog(null)} title="Log a data subject request"
        fields={[
          { name: "requesterName", label: "Requester", required: true },
          { name: "requesterContact", label: "Email or phone", required: true },
          { name: "userId", label: "Customer id (if known)" },
          { name: "kind", label: "Request", type: "select", required: true, options: ["access", "correction", "deletion", "objection", "other"].map((v) => ({ value: v, label: v })) },
          { name: "channel", label: "Received by", type: "select", options: ["email", "app", "letter", "phone"].map((v) => ({ value: v, label: v })) },
        ]} initial={{ kind: "access", channel: "email" }}
        onSubmit={(v) => call(() => api.post("/admin/compliance/popia/dsars", { ...v, userId: v.userId || null }), "Request logged")} />
      <FormDialog open={dialog?.kind === "dsar"} onOpenChange={(o) => !o && setDialog(null)} title={`Update ${dialog?.item?.reference ?? ""}`}
        description="Verify the requester's identity before answering. A deletion of identity or transaction records can be refused where FICA requires them to be kept — record that ground."
        fields={[
          { name: "identityVerified", label: "Identity verified", type: "checkbox" },
          { name: "outcome", label: "What was provided or done", type: "textarea" },
          { name: "refusalGround", label: "Ground for refusing (if refused)", type: "textarea" },
          { name: "status", label: "Status", type: "select", options: ["received", "verifying", "in_progress", "completed", "refused", "withdrawn"].map((v) => ({ value: v, label: v })) },
        ]} initial={{ identityVerified: !!dialog?.item?.identityVerifiedAt, outcome: dialog?.item?.outcome ?? "", refusalGround: dialog?.item?.refusalGround ?? "", status: dialog?.item?.status }}
        onSubmit={(v) => call(() => api.patch(`/admin/compliance/popia/dsars/${dialog?.item?.id}`, {
          ...(v.identityVerified && !dialog?.item?.identityVerifiedAt ? { identityVerifiedAt: null } : {}),
          outcome: v.outcome, refusalGround: v.refusalGround, status: v.status }), "Request updated")} />
      <FormDialog open={dialog?.kind === "incident-new"} onOpenChange={(o) => !o && setDialog(null)} title="Report a security compromise"
        fields={[
          { name: "title", label: "What happened", required: true },
          { name: "description", label: "Details", type: "textarea", required: true },
          { name: "severity", label: "Severity", type: "select", required: true, options: ["low", "medium", "high", "critical"].map((v) => ({ value: v, label: v })) },
          { name: "dataCategories", label: "Personal information involved (comma separated)" },
          { name: "affectedCount", label: "People affected (estimate)", type: "number" },
        ]} initial={{ severity: "medium" }}
        onSubmit={(v) => call(() => api.post("/admin/compliance/popia/incidents", { ...v, dataCategories: list(v.dataCategories),
          affectedCount: v.affectedCount ? Number(v.affectedCount) : null }), "Incident recorded")} />
      <FormDialog open={dialog?.kind === "incident"} onOpenChange={(o) => !o && setDialog(null)} title={`Update ${dialog?.item?.reference ?? ""}`}
        description="Dates as YYYY-MM-DD HH:MM. Closing needs the notification dates (or why notification wasn't required), the root cause and the remediation."
        fields={[
          { name: "containedAt", label: "Contained at" },
          { name: "regulatorNotifiedAt", label: "Information Regulator notified at" },
          { name: "regulatorReference", label: "Regulator's reference" },
          { name: "subjectsNotifiedAt", label: "People affected notified at" },
          { name: "notNotifiedReason", label: "Why notification wasn't required (if so)", type: "textarea" },
          { name: "rootCause", label: "Root cause", type: "textarea" },
          { name: "remediation", label: "Remediation", type: "textarea" },
          { name: "status", label: "Status", type: "select", options: ["open", "contained", "notified", "closed"].map((v) => ({ value: v, label: v })) },
        ]} initial={{ status: dialog?.item?.status }}
        onSubmit={(v) => {
          const body: Record<string, unknown> = {}
          for (const [k, val] of Object.entries(v)) if (val !== "" && val !== undefined) body[k] = k.endsWith("At") ? new Date(String(val)).toISOString() : val
          return call(() => api.patch(`/admin/compliance/popia/incidents/${dialog?.item?.id}`, body), "Incident updated")
        }} />
      <FormDialog open={dialog?.kind === "partner-new" || dialog?.kind === "partner"} onOpenChange={(o) => !o && setDialog(null)}
        title={dialog?.kind === "partner" ? `Edit ${dialog.item.name}` : "Add a cross-border partner"}
        description="Record where the partner stores and processes the data, on which POPIA s72 ground, and the agreement. A partner can be marked active only when all three are recorded."
        fields={[
          ...(dialog?.kind === "partner-new" ? [{ name: "name", label: "Partner", required: true }] : []),
          { name: "purpose", label: "What it does with the data", type: "textarea", required: true },
          { name: "dataCategories", label: "Data shared (comma separated)" },
          { name: "countries", label: "Countries (ISO codes, comma separated)" },
          { name: "s72Ground", label: "s72 ground", type: "select", options: GROUNDS },
          { name: "agreementReference", label: "Agreement (name / date / reference)" },
          { name: "lastReviewedOn", label: "Last reviewed (YYYY-MM-DD)" },
          { name: "status", label: "Status", type: "select", options: ["pending_review", "active", "ended"].map((v) => ({ value: v, label: v })) },
        ]}
        initial={dialog?.item ? { ...dialog.item, dataCategories: dialog.item.dataCategories.join(", "), countries: dialog.item.countries.join(", ") } : { s72Ground: "to_be_confirmed", status: "pending_review" }}
        onSubmit={(v) => {
          const body = { ...v, dataCategories: list(v.dataCategories), countries: list(v.countries), lastReviewedOn: v.lastReviewedOn || null }
          return dialog?.kind === "partner"
            ? call(() => api.patch(`/admin/compliance/popia/partners/${dialog.item.id}`, body), "Partner updated")
            : call(() => api.post("/admin/compliance/popia/partners", body), "Partner added")
        }} />
    </Page>
  )
}
