import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Pager, Section, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

type Payout = {
  id: string; reference: string; status: string; statusLabel: string; sendCurrency: string; sendAmount: string; fee: string; total: string
  receiveCurrency: string; receiveAmount: string; rail: string; providerReference: string | null; failureReason: string | null
  reviewNote: string | null; createdAt: string; purpose: string | null
  beneficiary: { name: string; country: string; method: string } | null
  merchant: { id: string; name: string; country: string } | null
}
type List = { items: Payout[]; total: number; pages: number; thresholds: Record<string, string> }

/** Merchant global payouts. Payouts at or above the review threshold wait here, with the money already held in
 *  transit, until an admin releases or rejects them (danger code + reason). Rejection returns the full amount. */
type Batch = { id: string; name: string; status: string; sourceCurrency: string; itemCount: number; validCount: number
  totalSend: string; totalFee: string; counts: Record<string, number>; createdAt: string | null
  merchant: { id: string; name: string } | null }

export default function GlobalPayoutsAdminPage() {
  const perms = usePermissions()
  const [status, setStatus] = useState("under_review")
  const [page, setPage] = useState(1)
  const q = useApi<List>(["adm-gpo", status, page], "/admin/global-payouts", { status: status || undefined, page })
  const act = useAction([["adm-gpo"]])
  const [deciding, setDeciding] = useState<{ p: Payout; decision: "approve" | "reject" } | null>(null)
  const [editing, setEditing] = useState(false)
  const batches = useApi<Batch[]>(["adm-gpo-batches"], "/admin/global-payouts/batches")

  return (
    <Page title="Global payouts" subtitle="Merchants paying out their balance to beneficiaries in other countries and currencies. Completed only on the payout partner's confirmation.">
      <div className="flex gap-2 flex-wrap items-center">
        {["under_review", "pending_approval", "submitted", "paid", "reversed", "rejected", ""].map((s) => (
          <Button key={s || "all"} size="sm" variant={status === s ? "default" : "outline"} onClick={() => { setStatus(s); setPage(1) }}>{(s || "all").replace(/_/g, " ")}</Button>))}
        {q.data && <span className="text-sm text-muted-foreground ml-2">Review at or above: {Object.entries(q.data.thresholds).map(([c, v]) => money(v, c)).join(" · ")}</span>}
        {perms.can("compliance.manage") && <Button size="sm" variant="outline" onClick={() => setEditing(true)}>Change thresholds</Button>}
      </div>
      <Section title={status ? status.replace(/_/g, " ") : "All payouts"}>
        <DataTable rows={q.data?.items} loading={q.isLoading} error={q.error} rowKey={(p) => p.id} empty="Nothing here."
          columns={[
            { header: "Created", cell: (p) => <span className="text-xs whitespace-nowrap">{when(p.createdAt)}</span> },
            { header: "Merchant", cell: (p) => <div><p>{p.merchant?.name}</p><p className="text-xs text-muted-foreground">{p.merchant?.country} · {p.reference}</p></div> },
            { header: "Beneficiary", cell: (p) => <div><p>{p.beneficiary?.name}</p><p className="text-xs text-muted-foreground">{p.beneficiary?.country} · {p.beneficiary?.method} · {p.purpose ?? "—"}</p></div> },
            { header: "Amount", className: "text-right", cell: (p) => <div><p>{money(p.total, p.sendCurrency)}</p><p className="text-xs text-muted-foreground">→ {money(p.receiveAmount, p.receiveCurrency)}</p></div> },
            { header: "Rail", cell: (p) => <span className="font-mono text-xs">{p.rail}{p.providerReference ? ` · ${p.providerReference}` : ""}</span> },
            { header: "Status", cell: (p) => <div><StatusBadge value={p.status} />{(p.failureReason || p.reviewNote) && <p className="text-xs text-muted-foreground max-w-[220px]">{p.failureReason || p.reviewNote}</p>}</div> },
            { header: "", className: "text-right whitespace-nowrap", cell: (p) => p.status === "under_review" && perms.can("approvals.decide") ? <div className="flex gap-1 justify-end">
                <Button size="sm" onClick={() => setDeciding({ p, decision: "approve" })}>Release</Button>
                <Button size="sm" variant="outline" className="text-destructive" onClick={() => setDeciding({ p, decision: "reject" })}>Reject</Button></div> : null },
          ]} />
        {q.data && q.data.pages > 1 && <Pager page={page} pages={q.data.pages} total={q.data.total} onPage={setPage} />}
      </Section>
      {deciding && <FormDialog open={!!deciding} onOpenChange={(o) => !o && setDeciding(null)}
        title={`${deciding.decision === "approve" ? "Release" : "Reject"} ${deciding.p.reference}`}
        description={deciding.decision === "approve" ? `Sends ${money(deciding.p.total, deciding.p.sendCurrency)} to the payout partner.` : "The full amount, fee included, goes back to the merchant's balance. The merchant sees your reason."}
        fields={[{ name: "note", label: deciding.decision === "approve" ? "Note (optional)" : "Reason", type: "textarea", required: deciding.decision === "reject" }]}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: `/admin/global-payouts/${deciding.p.id}/review`, body: { decision: deciding.decision, note: v.note || undefined }, success: "Done" }).then(() => setDeciding(null)).catch(() => {})} />}
      <FormDialog open={editing} onOpenChange={setEditing} title="Review thresholds"
        description="Merchant payouts at or above these amounts (including the fee) wait for review here. Use 0 to review none in that currency."
        initial={q.data?.thresholds ?? {}}
        fields={Object.keys(q.data?.thresholds ?? { USD: "", ZAR: "", BWP: "" }).map((c) => ({ name: c, label: c, type: "number" as const }))}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ method: "put", url: "/admin/global-payouts/thresholds", body: { thresholds: Object.fromEntries(Object.entries(v).map(([k, x]) => [k, String(x)])) }, success: "Thresholds saved" }).catch(() => {})} />
      <Section title="Bulk payouts (batches)">
        <DataTable rows={batches.data} loading={batches.isLoading} error={batches.error} rowKey={(b) => b.id} empty="No bulk payouts yet."
          columns={[
            { header: "Created", cell: (b) => <span className="text-xs whitespace-nowrap">{when(b.createdAt)}</span> },
            { header: "Merchant", cell: (b) => <div><p>{b.merchant?.name}</p><p className="text-xs text-muted-foreground">{b.name}</p></div> },
            { header: "Rows", cell: (b) => <span className="text-sm">{b.validCount}/{b.itemCount} valid · {b.counts.created ?? 0} paid · {b.counts.failed ?? 0} failed</span> },
            { header: "Total", className: "text-right", cell: (b) => <div><p>{money(b.totalSend, b.sourceCurrency)}</p><p className="text-xs text-muted-foreground">fees {money(b.totalFee, b.sourceCurrency)}</p></div> },
            { header: "Status", cell: (b) => <StatusBadge value={b.status} /> },
          ]} />
        <p className="text-xs text-muted-foreground mt-2">Each row is an ordinary merchant payout above: the review threshold applies per payment.</p>
      </Section>
    </Page>
  )
}
