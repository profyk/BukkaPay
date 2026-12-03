import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { DataTable, Page, Section, StatusBadge, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

type Delivery = { id: string; eventId: string; type: string; status: string; attempts: number; lastStatusCode: number | null; lastError: string | null; url: string | null; createdAt: string; deliveredAt: string | null; replayOf: string | null; replayedBy: string | null }
type Usage = { days: { day: string; requests: number; errors: number }[]; recent: { at: string; method: string; path: string; status: number; ms: number; key: string | null }[] }

/** Merchants' webhook deliveries (retries, dead letters, replays) and API usage. Replays resend the same event id,
 *  so merchants that de-duplicate process it once. Payloads stay out of this view. */
export default function DeveloperAdminPage() {
  const perms = usePermissions()
  const [status, setStatus] = useState("failed")
  const [merchantId, setMerchantId] = useState("")
  const deliveries = useApi<Delivery[]>(["adm-deliveries", status, merchantId], "/admin/developer/deliveries",
    { status: status || undefined, merchantId: merchantId || undefined })
  const usage = useApi<Usage>(["adm-usage", merchantId], "/admin/developer/usage", { merchantId }, { enabled: merchantId.length === 36 })
  const act = useAction([["adm-deliveries"]])

  return (
    <Page title="Developer platform" subtitle="Webhook deliveries to merchants' systems and their API usage. A delivery that failed every retry is a dead letter: replay it once the merchant's endpoint is fixed.">
      <div className="flex gap-2 flex-wrap items-center">
        {["failed", "pending", "succeeded", ""].map((s) => (
          <Button key={s || "all"} size="sm" variant={status === s ? "default" : "outline"} onClick={() => setStatus(s)}>{s === "failed" ? "dead letters" : s === "pending" ? "retrying" : s || "all"}</Button>))}
        <Input className="max-w-xs" placeholder="Merchant ID (optional)" value={merchantId} onChange={(e) => setMerchantId(e.target.value.trim())} />
      </div>
      <Section title="Deliveries">
        <DataTable rows={deliveries.data} loading={deliveries.isLoading} error={deliveries.error} rowKey={(d) => d.id} empty="Nothing here."
          columns={[
            { header: "When", cell: (d) => <span className="text-xs whitespace-nowrap">{when(d.createdAt)}</span> },
            { header: "Event", cell: (d) => <div><p>{d.type}</p><p className="font-mono text-xs text-muted-foreground">{d.eventId}{d.replayOf ? ` · replay by ${d.replayedBy}` : ""}</p></div> },
            { header: "Endpoint", cell: (d) => <span className="font-mono text-xs break-all">{d.url}</span> },
            { header: "Status", cell: (d) => <div><StatusBadge value={d.status} />{d.lastError && <p className="text-xs text-destructive">{d.lastError}</p>}</div> },
            { header: "Tries", className: "text-right", cell: (d) => d.attempts },
            { header: "", className: "text-right", cell: (d) => d.status !== "pending" && perms.can("support.manage")
                ? <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({ url: `/admin/developer/deliveries/${d.id}/replay`, success: "Replay queued" })}>Replay</Button> : null },
          ]} />
      </Section>
      {usage.data && (
        <Section title="API usage (30 days)">
          <DataTable rows={usage.data.days} rowKey={(d) => d.day} empty="No API requests."
            columns={[{ header: "Day", cell: (d) => d.day }, { header: "Requests", className: "text-right", cell: (d) => d.requests },
              { header: "Errors", className: "text-right", cell: (d) => d.errors }]} />
          <DataTable rows={usage.data.recent} rowKey={(r) => r.at + r.path} empty=""
            columns={[{ header: "When", cell: (r) => <span className="text-xs">{when(r.at)}</span> }, { header: "Request", cell: (r) => <span className="font-mono text-xs">{r.method} {r.path}</span> },
              { header: "Status", cell: (r) => <StatusBadge value={String(r.status)} /> }, { header: "ms", className: "text-right", cell: (r) => r.ms }, { header: "Key", cell: (r) => <span className="font-mono text-xs">{r.key}</span> }]} />
        </Section>
      )}
    </Page>
  )
}
