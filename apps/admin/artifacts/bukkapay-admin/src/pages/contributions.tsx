import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, Stat, money, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"
import { useToast } from "@/hooks/use-toast"
import { copyText } from "@/lib/clipboard"

type Row = {
  id: string; title: string; type: string | null; currency: string; organiser: { id: string; name: string; verified: boolean }
  contributions: number; collected: string; fees: string; toOrganiser: string; target: string | null; endsAt: string | null
  open: boolean; suspendedReason: string | null; linkId: string; shareUrl: string; createdAt: string | null
}
type Report = { items: Row[]; totals: { currency: string; campaigns: number; collected: string; fees: string }[] }
type Detail = { title: string; currency: string; destination: string; contributionsList: { name: string; amount: string; fee: string; net: string; method: string | null; at: string }[] }

/** Contribution campaigns (funerals, church, weddings, events…): what each collected, BukkaPay's fee revenue and
 *  what reached the organiser's wallet. Suspending stops new contributions (danger code + reason). */
export default function ContributionsAdminPage() {
  const perms = usePermissions()
  const { toast } = useToast()
  const [status, setStatus] = useState("")
  const [openId, setOpenId] = useState<string | null>(null)
  const [suspending, setSuspending] = useState<Row | null>(null)
  const report = useApi<Report>(["contrib-report", status], "/admin/contributions", { status: status || undefined })
  const detail = useApi<Detail>(["contrib-detail", openId], `/admin/contributions/${openId}`, undefined, { enabled: !!openId })
  const act = useAction([["contrib-report"], ["contrib-detail"]])
  const copy = async (url: string) => (await copyText(url))
    ? toast({ title: "Link copied" })
    : toast({ title: "Couldn't copy", description: "Your browser blocked the clipboard. Open the link and copy it from the address bar.", variant: "destructive" })

  return (
    <Page title="Contributions" subtitle="Crowdfunding links. Every contribution goes straight to the organiser's wallet; BukkaPay keeps the contribution fee (Fees → contribution).">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {(report.data?.totals || []).map((t) => (
          <Stat key={t.currency} label={`${t.currency} · ${t.campaigns} campaigns`}
            value={<span>{money(t.collected, t.currency)}<span className="block text-xs font-medium text-emerald-600">fees {money(t.fees, t.currency)}</span></span>} />
        ))}
      </div>
      <div className="flex gap-2 flex-wrap">
        {[["", "All"], ["open", "Open"], ["ended", "Ended"], ["suspended", "Suspended"]].map(([v, l]) => (
          <Button key={v} size="sm" variant={status === v ? "default" : "outline"} onClick={() => setStatus(v)}>{l}</Button>
        ))}
      </div>
      <Section title="Campaigns">
        <DataTable rows={report.data?.items} loading={report.isLoading} error={report.error} rowKey={(r) => r.id} empty="No contributions yet."
          columns={[
            { header: "Campaign", cell: (r) => <div><p className="font-medium">{r.title}</p><p className="text-xs text-muted-foreground">{r.type} · started {when(r.createdAt)}</p></div> },
            { header: "Organiser (money lands here)", cell: (r) => <span>{r.organiser.name}{r.organiser.verified ? " ✓" : <span className="text-xs text-amber-600"> · not verified</span>}</span> },
            { header: "Collected", cell: (r) => <div><p className="font-semibold">{money(r.collected, r.currency)}</p><p className="text-xs text-muted-foreground">{r.contributions} contributions{r.target ? ` · target ${money(r.target, r.currency)}` : ""}</p></div> },
            { header: "Fees / to organiser", cell: (r) => <span className="text-sm">{money(r.fees, r.currency)} / {money(r.toOrganiser, r.currency)}</span> },
            { header: "Ends", cell: (r) => <span className={`text-xs ${r.open ? "" : "text-destructive"}`}>{r.suspendedReason ? `Suspended: ${r.suspendedReason}` : r.open ? when(r.endsAt) : `Ended ${when(r.endsAt)}`}</span> },
            { header: "", className: "text-right whitespace-nowrap", cell: (r) => <div className="flex gap-1 justify-end">
                <Button size="sm" variant="outline" onClick={() => setOpenId(r.id)}>View</Button>
                <Button size="sm" variant="outline" onClick={() => copy(r.shareUrl)}>Copy link</Button>
                <Button size="sm" variant="outline" asChild><a href={r.shareUrl} target="_blank" rel="noopener noreferrer">Open</a></Button>
                {r.open && perms.can("compliance.manage") && <Button size="sm" variant="outline" className="text-destructive" onClick={() => setSuspending(r)}>Suspend</Button>}
              </div> },
          ]} />
      </Section>
      {openId && (
        <Section title={detail.data ? `Who gave · ${detail.data.title}` : "Loading…"} actions={<Button size="sm" variant="ghost" onClick={() => setOpenId(null)}>Close</Button>}>
          {detail.data && <p className="text-sm text-muted-foreground">{detail.data.destination}</p>}
          <DataTable rows={detail.data?.contributionsList} loading={detail.isLoading} rowKey={(c) => c.at + c.name + c.amount} empty="No contributions yet."
            columns={[
              { header: "When", cell: (c) => <span className="text-xs">{when(c.at)}</span> },
              { header: "From", cell: (c) => c.name },
              { header: "Method", cell: (c) => c.method || "—" },
              { header: "Amount", cell: (c) => money(c.amount, detail.data!.currency) },
              { header: "Fee", cell: (c) => money(c.fee, detail.data!.currency) },
              { header: "To organiser", cell: (c) => money(c.net, detail.data!.currency) },
            ]} />
        </Section>
      )}
      {suspending && (
        <FormDialog open={!!suspending} onOpenChange={(o) => !o && setSuspending(null)} title={`Suspend ${suspending.title}`}
          description="The link stops taking contributions at once and the organiser is notified with your reason. Money already received stays in their wallet; freeze the account separately if needed. You'll be asked for your danger code."
          fields={[{ name: "reason", label: "Reason (shown to the organiser)", type: "textarea", required: true }]}
          busy={act.isPending} submitLabel="Suspend"
          onSubmit={(v) => act.mutateAsync({ url: `/admin/contributions/${suspending.id}/suspend`, body: { reason: v.reason }, success: "Suspended" })
            .then(() => setSuspending(null)).catch(() => {})} />
      )}
    </Page>
  )
}
