import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"

/** Card disputes customers open from the app (a payment they don't recognise, didn't receive, were charged twice…).
 *  Operations raises each with the card network (Submit, with the network's case id), then records the outcome:
 *  Won credits the customer's wallet exactly once; Lost closes it. Deciding needs the danger code. */

type Dispute = { id: string; cardId: string; userId: string; status: string; reason: string; details: string | null
  amount: string; currency: string; issuerDisputeId: string | null; createdAt: string; resolvedAt: string | null }

const REASON: Record<string, string> = {
  not_recognised: "Doesn't recognise it", not_received: "Paid, not received", duplicate: "Charged twice",
  wrong_amount: "Wrong amount", cancelled_subscription: "Cancelled subscription", other: "Other",
}
const TABS: [string, string][] = [["opened", "New"], ["submitted", "With the network"], ["won", "Won"], ["lost", "Lost"], ["withdrawn", "Withdrawn"], ["", "All"]]

export default function CardDisputesPage() {
  const [status, setStatus] = useState("opened")
  const list = useApi<Dispute[]>(["card-disputes", status], "/admin/cards/disputes", { status: status || undefined })
  const counts = useApi<Dispute[]>(["card-disputes", "all"], "/admin/cards/disputes")
  const action = useAction([["card-disputes"]])
  const [deciding, setDeciding] = useState<{ d: Dispute; outcome: "submitted" | "won" | "lost" } | null>(null)
  const n = (s: string) => (counts.data ?? []).filter((d) => d.status === s).length

  return (
    <Page title="Card disputes" subtitle="Payments customers have disputed. Raise each with the card network, then record the outcome: Won refunds the customer once.">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="New" value={n("opened")} tone={n("opened") ? "warn" : "good"} />
        <Stat label="With the network" value={n("submitted")} />
        <Stat label="Won" value={n("won")} tone="good" />
        <Stat label="Lost" value={n("lost")} />
      </div>
      <div className="flex flex-wrap gap-2">
        {TABS.map(([s, label]) => (
          <Button key={label} size="sm" variant={status === s ? "default" : "outline"} onClick={() => setStatus(s)}>{label}</Button>
        ))}
      </div>
      <DataTable rows={list.data} loading={list.isLoading} error={list.error} rowKey={(d) => d.id} empty="No disputes here."
        columns={[
          { header: "Opened", cell: (d) => when(d.createdAt) },
          { header: "Reason", cell: (d) => <div><p className="font-semibold">{REASON[d.reason] ?? d.reason}</p>
            {d.details && <p className="text-xs text-muted-foreground max-w-xs line-clamp-2">{d.details}</p>}</div> },
          { header: "Amount", cell: (d) => money(d.amount, d.currency) },
          { header: "Network case", cell: (d) => <span className="font-mono text-xs">{d.issuerDisputeId ?? "—"}</span> },
          { header: "Status", cell: (d) => <StatusBadge value={d.status} /> },
          { header: "", cell: (d) => d.status === "opened" || d.status === "submitted" ? (
            <div className="flex gap-1 justify-end">
              {d.status === "opened" && <Button size="sm" variant="outline" onClick={() => setDeciding({ d, outcome: "submitted" })}>Submit</Button>}
              <Button size="sm" onClick={() => setDeciding({ d, outcome: "won" })}>Won</Button>
              <Button size="sm" variant="outline" onClick={() => setDeciding({ d, outcome: "lost" })}>Lost</Button>
            </div>
          ) : d.resolvedAt ? <span className="text-xs text-muted-foreground">{when(d.resolvedAt)}</span> : null },
        ]} />

      <FormDialog open={!!deciding} onOpenChange={(o) => { if (!o) setDeciding(null) }}
        title={deciding ? { submitted: "Submit to the card network", won: "Record: dispute won", lost: "Record: dispute lost" }[deciding.outcome] : ""}
        description={deciding?.outcome === "won" ? `The customer is credited ${money(deciding.d.amount, deciding.d.currency)} once.`
          : deciding?.outcome === "lost" ? "The customer is told the dispute wasn't upheld. Nothing is credited."
          : "Record the card network's case reference so the outcome can be matched later."}
        submitLabel="Confirm" busy={action.isPending}
        fields={[
          ...(deciding?.outcome === "submitted" ? [{ name: "issuerDisputeId", label: "Network case reference", required: true }] : []),
          { name: "note", label: "Note (kept in the audit log)", type: "textarea" as const, required: deciding?.outcome !== "submitted" },
        ]}
        onSubmit={async (v) => {
          if (!deciding) return
          await action.mutateAsync({ url: `/admin/cards/disputes/${deciding.d.id}`, body: { outcome: deciding.outcome, ...v },
            success: deciding.outcome === "won" ? "Recorded as won — customer credited" : "Saved" })
          setDeciding(null)
        }} />
    </Page>
  )
}
