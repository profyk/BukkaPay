import { useState } from "react"
import { Link } from "wouter"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Pager, Section, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

type Sub = {
  id: string; status: string; productName: string | null; planName: string | null; merchantName: string | null; currency: string
  amount: string; every: string; nextBillingAt: string | null; currentPeriodEnd: string; cancelAtPeriodEnd: boolean
  failedAttempts: number; graceUntil: string | null; createdAt: string; customer: { id: string; name: string | null }
}
type Detail = Sub & {
  mandates: { id: string; wording: string; maxAmount: string; currency: string; acceptedAt: string; ip: string | null; platform: string | null; revokedAt: string | null; revokedBy: string | null; current: boolean }[]
  invoices: { number: string; status: string; amount: string; fee: string; periodStart: string; attempts: number }[]
  attempts: { attemptNo: number; status: string; reason: string | null; at: string }[]
  events: { type: string; actor: string; at: string }[]
}

/** Customer subscriptions: billing health, failed renewals, the authorisations customers gave.
 *  Admins investigate and can cancel (danger code + reason); they can never create or edit an authorisation. */
export default function SubscriptionsAdminPage() {
  const perms = usePermissions()
  const [status, setStatus] = useState("")
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<string | null>(null)
  const [cancelling, setCancelling] = useState(false)
  const list = useApi<{ items: Sub[]; pages: number; total: number }>(["adm-subs", status, page], "/admin/subscriptions", { status: status || undefined, page })
  const detail = useApi<Detail>(["adm-sub", open], `/admin/subscriptions/${open}`, undefined, { enabled: !!open })
  const act = useAction([["adm-subs"], ["adm-sub", open]])
  const d = open ? detail.data : undefined

  return (
    <Page title="Subscriptions" subtitle="Customers' subscriptions to marketplace merchants, renewed from their wallet under the authorisation they accepted. Failed renewals retry for 7 days, then the subscription ends.">
      <div className="flex gap-2 flex-wrap">{["", "active", "trialing", "past_due", "cancelled", "expired"].map((s) => (
        <Button key={s || "all"} size="sm" variant={status === s ? "default" : "outline"} onClick={() => { setStatus(s); setPage(1) }}>{(s || "all").replace("_", " ")}</Button>))}</div>
      <DataTable rows={list.data?.items} loading={list.isLoading} error={list.error} rowKey={(s) => s.id} empty="No subscriptions." onRowClick={(s) => setOpen(s.id)}
        columns={[
          { header: "Customer", cell: (s) => <Link href={`/users/${s.customer.id}`}><span className="text-primary hover:underline cursor-pointer" onClick={(e) => e.stopPropagation()}>{s.customer.name}</span></Link> },
          { header: "Product", cell: (s) => <div><p>{s.productName}</p><p className="text-xs text-muted-foreground">{s.merchantName} · {s.planName}</p></div> },
          { header: "Amount", className: "text-right", cell: (s) => <span>{money(s.amount, s.currency)} <span className="text-xs text-muted-foreground">{s.every}</span></span> },
          { header: "Status", cell: (s) => <div><StatusBadge value={s.status} />{s.status === "past_due" && <p className="text-xs text-destructive">{s.failedAttempts} failed · grace until {when(s.graceUntil)}</p>}</div> },
          { header: "Next payment", cell: (s) => s.nextBillingAt && !s.cancelAtPeriodEnd ? when(s.nextBillingAt) : "—" },
        ]} />
      {list.data && list.data.pages > 1 && <Pager page={page} pages={list.data.pages} total={list.data.total} onPage={setPage} />}

      {d && (
        <Section title={`${d.productName} · ${d.customer?.name ?? ""}`} actions={<div className="flex gap-2">
          {perms.can("merchants.manage") && ["active", "trialing", "past_due"].includes(d.status) && <Button size="sm" variant="outline" className="text-destructive" onClick={() => setCancelling(true)}>Cancel subscription</Button>}
          <Button size="sm" variant="outline" onClick={() => setOpen(null)}>Close</Button></div>}>
          <h3 className="font-semibold text-sm">Authorisations (read-only)</h3>
          <div className="space-y-2 mt-2">{d.mandates.map((m) => (
            <div key={m.id} className={`rounded-lg border p-3 text-sm ${m.current ? "border-primary" : ""}`}>
              <p>{m.wording}</p>
              <p className="text-xs text-muted-foreground mt-1">Max {money(m.maxAmount, m.currency)} · accepted {when(m.acceptedAt)} · {m.platform ?? "?"} · {m.ip ?? "—"}{m.revokedAt ? ` · withdrawn ${when(m.revokedAt)} by ${m.revokedBy}` : ""}{m.current ? " · current" : ""}</p>
            </div>))}</div>
          <div className="grid md:grid-cols-2 gap-4 mt-4">
            <DataTable rows={d.invoices} rowKey={(i) => i.number} empty="No invoices."
              columns={[{ header: "Invoice", cell: (i) => <span className="font-mono text-xs">{i.number}</span> }, { header: "Period", cell: (i) => when(i.periodStart) },
                { header: "Amount", cell: (i) => money(i.amount, d.currency) }, { header: "Status", cell: (i) => <StatusBadge value={i.status} /> }, { header: "Tries", cell: (i) => i.attempts }]} />
            <DataTable rows={d.attempts} rowKey={(a) => `${a.attemptNo}-${a.at}`} empty="No payment attempts."
              columns={[{ header: "When", cell: (a) => <span className="text-xs">{when(a.at)}</span> }, { header: "#", cell: (a) => a.attemptNo },
                { header: "Result", cell: (a) => <StatusBadge value={a.status} /> }, { header: "Reason", cell: (a) => <span className="text-xs">{a.reason ?? "—"}</span> }]} />
          </div>
          <DataTable rows={d.events} rowKey={(e) => `${e.type}-${e.at}`} empty="No events."
            columns={[{ header: "When", cell: (e) => <span className="text-xs">{when(e.at)}</span> }, { header: "Event", cell: (e) => e.type.replace(/_/g, " ") }, { header: "By", cell: (e) => e.actor }]} />
        </Section>
      )}
      <FormDialog open={cancelling} onOpenChange={setCancelling} title="Cancel this subscription"
        description="Stops every future payment now and tells the customer. Refunds, if due, are made by the merchant. You'll be asked for your danger code."
        fields={[{ name: "reason", label: "Reason (at least 10 characters)", type: "textarea", required: true }]}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: `/admin/subscriptions/${open}/cancel`, body: { reason: v.reason }, success: "Cancelled" }).catch(() => {})} />
    </Page>
  )
}
