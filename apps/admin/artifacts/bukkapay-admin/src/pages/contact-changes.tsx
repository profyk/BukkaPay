import { useState } from "react"
import { Link } from "wouter"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Pager, StatusBadge, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"
import type { ContactChange } from "@/pages/user-detail"

type Paged = { items: ContactChange[]; total: number; page: number; pages: number }
const STATUSES = ["all", "pending", "completed", "failed", "cancelled", "expired"]

/** Every email / mobile number change request: the audit trail. Admins facilitate; only the customer completes. */
export default function ContactChangesPage() {
  const [status, setStatus] = useState("all")
  const [page, setPage] = useState(1)
  const perms = usePermissions()
  const q = useApi<Paged>(["contact-changes", status, page], "/admin/contact-changes", { page, status: status === "all" ? undefined : status })
  const act = useAction([["contact-changes"]])
  return (
    <Page title="Email & number changes"
      subtitle="Every change request, kept as the audit trail. A change completes only when the customer enters the code sent to their current contact and the code sent to the new one, with their password or PIN. Admins can open, resend or cancel a request — never complete it.">
      <div className="flex gap-2 flex-wrap">
        {STATUSES.map((s) => <Button key={s} size="sm" variant={status === s ? "default" : "outline"} onClick={() => { setStatus(s); setPage(1) }}>{s}</Button>)}
      </div>
      <DataTable rows={q.data?.items} loading={q.isLoading} error={q.error} rowKey={(c) => c.id} empty="No change requests."
        columns={[
          { header: "Opened", cell: (c) => <span className="text-xs whitespace-nowrap">{when(c.createdAt)}</span> },
          { header: "Customer", cell: (c) => <Link href={`/users/${c.userId}`}><span className="text-primary hover:underline cursor-pointer">{c.userName ?? "Open"}</span></Link> },
          { header: "Change", cell: (c) => <div><p>{c.kind === "phone" ? "Mobile number" : "Email"}</p><p className="text-xs text-muted-foreground font-mono">{c.oldValue ?? "—"} → {c.newValue}</p></div> },
          { header: "Opened by", cell: (c) => <span className="text-xs">{c.initiatedBy === "admin" ? `Support${c.adminNote ? ` · ${c.adminNote}` : ""}` : "Customer"}<span className="block text-muted-foreground">{c.ip ?? ""}</span></span> },
          { header: "Status", cell: (c) => <div><StatusBadge value={c.status} />{c.failureReason && <p className="text-xs text-muted-foreground">{c.failureReason}</p>}{c.completedAt && <p className="text-xs text-muted-foreground">done {when(c.completedAt)}</p>}</div> },
          { header: "Wrong tries", className: "text-right", cell: (c) => c.attempts },
          { header: "", className: "text-right", cell: (c) => c.status === "pending" && perms.can("users.manage")
              ? <Button size="sm" variant="outline" className="text-destructive" disabled={act.isPending}
                  onClick={() => act.mutate({ url: `/admin/contact-changes/${c.id}/cancel`, body: { reason: "Cancelled by support" }, success: "Request cancelled" })}>Cancel</Button>
              : null },
        ]} />
      {q.data && q.data.pages > 1 && <Pager page={page} pages={q.data.pages} total={q.data.total} onPage={setPage} />}
    </Page>
  )
}
