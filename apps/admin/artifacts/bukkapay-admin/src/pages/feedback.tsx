import { useState } from "react"
import { Star } from "lucide-react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, Stat, StatusBadge, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

/** What customers and merchants tell us: app ratings, NPS, ideas, bugs, complaints. Triage, tag, plan and reply
 *  (the reply reaches the person as an in-app notification). */

type Item = { id: string; source: string; kind: string; rating: number | null; nps: number | null; message: string | null
  status: string; reply: string | null; createdAt: string; userId: string | null; merchantId: string | null
  context: Record<string, string>; tags: string[]; adminNote: string | null; handledBy: string | null }
type Summary = { days: number; ratings: number; averageRating: number | null; stars: Record<string, number>; npsResponses: number
  nps: number | null; promoters: number; passives: number; detractors: number; byKind: Record<string, number>; open: number
  daily: { day: string; count: number; avgRating: number | null }[] }

const KINDS: [string, string][] = [["", "All"], ["rating", "Ratings"], ["nps", "Recommend"], ["idea", "Ideas"], ["bug", "Bugs"], ["complaint", "Complaints"], ["praise", "Praise"]]
const STATUSES: [string, string][] = [["", "Any status"], ["new", "New"], ["triaged", "Triaged"], ["planned", "Planned"], ["done", "Done"], ["wont_fix", "Won't fix"]]
const SOURCES: [string, string][] = [["", "Everyone"], ["customer_app", "Customers"], ["merchant_web", "Merchants"], ["pos_portal", "Developers"]]

const stars = (n: number | null) => n == null ? "—" : (
  <span className="inline-flex" aria-label={`${n} of 5 stars`}>{[1, 2, 3, 4, 5].map((i) =>
    <Star key={i} className={`w-3.5 h-3.5 ${i <= n ? "fill-amber-400 text-amber-400" : "text-muted-foreground/40"}`} />)}</span>
)

export default function FeedbackPage() {
  const perms = usePermissions()
  const [kind, setKind] = useState("")
  const [status, setStatus] = useState("new")
  const [source, setSource] = useState("")
  const [days, setDays] = useState(30)
  const [open, setOpen] = useState<Item | null>(null)
  const params = { kind: kind || undefined, status: status || undefined, source: source || undefined, days }
  const q = useApi<{ summary: Summary; items: Item[] }>(["feedback", kind, status, source, days], "/admin/feedback", params)
  const act = useAction([["feedback"]])
  const s = q.data?.summary
  const total = s ? Object.values(s.stars).reduce((a, b) => a + b, 0) : 0

  return (
    <Page title="Feedback" subtitle="Ratings, recommend scores, ideas, bugs and complaints from customers and merchants. Reply and it reaches them in the app.">
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <Stat label={`Average rating (${days} days)`} value={s?.averageRating != null ? `${s.averageRating.toFixed(2)} ★` : "—"}
          tone={s?.averageRating != null ? (s.averageRating >= 4.3 ? "good" : s.averageRating < 3.5 ? "bad" : "warn") : undefined} />
        <Stat label="NPS (−100…100)" value={s?.nps ?? "—"} tone={s?.nps != null ? (s.nps >= 30 ? "good" : s.nps < 0 ? "bad" : "warn") : undefined} />
        <Stat label="Ratings" value={s?.ratings ?? 0} />
        <Stat label="Recommend answers" value={s ? `${s.npsResponses} (${s.promoters}👍 ${s.detractors}👎)` : "0"} />
        <Stat label="Open (new + triaged)" value={s?.open ?? 0} tone={s?.open ? "warn" : "good"} />
      </div>

      {s && total > 0 && (
        <Section title="Star ratings">
          <div className="space-y-1.5 max-w-md">
            {[5, 4, 3, 2, 1].map((n) => {
              const c = s.stars[String(n)] ?? 0
              return (
                <div key={n} className="flex items-center gap-3 text-sm">
                  <span className="w-8 tabular-nums">{n} ★</span>
                  <div className="flex-1 h-2.5 rounded-full bg-muted overflow-hidden"><div className="h-full bg-amber-400" style={{ width: `${(100 * c) / total}%` }} /></div>
                  <span className="w-10 text-right tabular-nums text-muted-foreground">{c}</span>
                </div>
              )
            })}
          </div>
        </Section>
      )}

      <div className="flex flex-wrap gap-2 items-center">
        {KINDS.map(([v, l]) => <Button key={l} size="sm" variant={kind === v ? "default" : "outline"} onClick={() => setKind(v)}>{l}{v && s?.byKind[v] ? ` (${s.byKind[v]})` : ""}</Button>)}
      </div>
      <div className="flex flex-wrap gap-2 items-center">
        <select className="h-9 rounded-md border border-input bg-background px-2 text-sm" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          {STATUSES.map(([v, l]) => <option key={l} value={v}>{l}</option>)}</select>
        <select className="h-9 rounded-md border border-input bg-background px-2 text-sm" value={source} onChange={(e) => setSource(e.target.value)} aria-label="From">
          {SOURCES.map(([v, l]) => <option key={l} value={v}>{l}</option>)}</select>
        <select className="h-9 rounded-md border border-input bg-background px-2 text-sm" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period">
          {[7, 30, 90, 365].map((d) => <option key={d} value={d}>Last {d} days</option>)}</select>
      </div>

      <DataTable rows={q.data?.items} loading={q.isLoading} error={q.error} rowKey={(i) => i.id} empty="Nothing here yet."
        columns={[
          { header: "When", cell: (i) => when(i.createdAt) },
          { header: "From", cell: (i) => <span className="text-xs">{i.source === "merchant_web" ? "Merchant" : i.source === "customer_app" ? "Customer" : i.source}{i.context?.platform ? ` · ${i.context.platform}` : ""}</span> },
          { header: "Kind", cell: (i) => <span className="capitalize">{i.kind === "nps" ? "Recommend" : i.kind}</span> },
          { header: "Score", cell: (i) => i.rating != null ? stars(i.rating) : i.nps != null ? <span className={i.nps >= 9 ? "text-emerald-600" : i.nps <= 6 ? "text-destructive" : ""}>{i.nps}/10</span> : "—" },
          { header: "Message", cell: (i) => <div className="max-w-md"><p className="text-sm line-clamp-2">{i.message ?? ""}</p>
            {!!i.tags?.length && <p className="text-xs text-muted-foreground">{i.tags.map((t) => `#${t}`).join(" ")}</p>}</div> },
          { header: "Status", cell: (i) => <StatusBadge value={i.status} /> },
          { header: "", cell: (i) => perms.can("support.manage") ? <Button size="sm" variant="outline" onClick={() => setOpen(i)}>Handle</Button> : null },
        ]} />

      <FormDialog open={!!open} onOpenChange={(o) => { if (!o) setOpen(null) }}
        title="Handle feedback" description={open?.message ?? undefined} submitLabel="Save" busy={act.isPending}
        initial={open ? { status: open.status, tags: (open.tags ?? []).join(", "), adminNote: open.adminNote ?? "", reply: "" } : undefined}
        fields={[
          { name: "status", label: "Status", type: "select", options: STATUSES.filter(([v]) => v).map(([value, label]) => ({ value, label })) },
          { name: "tags", label: "Tags (comma separated, e.g. topups, kyc, speed)" },
          { name: "adminNote", label: "Internal note (only staff see this)", type: "textarea" },
          ...(open?.userId ? [{ name: "reply", label: "Reply to them (sent as an in-app notification)", type: "textarea" as const }] : []),
        ]}
        onSubmit={async (v: any) => {
          if (!open) return
          await act.mutateAsync({ method: "patch", url: `/admin/feedback/${open.id}`, success: v.reply ? "Saved and reply sent" : "Saved",
            body: { status: v.status, tags: String(v.tags || "").split(",").map((t) => t.trim()).filter(Boolean), adminNote: v.adminNote, reply: v.reply || undefined } })
          setOpen(null)
        }} />
    </Page>
  )
}
