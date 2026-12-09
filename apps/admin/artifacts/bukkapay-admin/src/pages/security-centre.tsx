import { useState } from "react"
import { ShieldAlert } from "lucide-react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, Stat, StatusBadge, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

/** Security Centre: failed sign-ins, PIN and code guesses, rate-limit hits, rejected provider webhooks and blocked
 *  visits — with the attacker's real IP — and IP blocking. Payment-provider webhooks are never blocked. */

type Summary = { hours: number; byKind: Record<string, number>; topIps: { ip: string; events: number; failures: number }[]
  hourly: { hour: string; events: number; high: number }[]; activeBlocks: number; high: number; autoBlockAfter: number }
type Event = { id: string; at: string; kind: string; severity: string; ip: string | null; userId: string | null; method: string | null
  path: string | null; status: number | null; userAgent: string | null; detail: Record<string, any> }
type Block = { id: string; cidr: string; source: string; reason: string; createdAt: string; expiresAt: string | null
  createdBy: string | null; liftedAt: string | null; liftedBy: string | null; active: boolean }

const KIND: Record<string, string> = {
  login_failed: "Failed sign-in", code_failed: "Wrong code (OTP / reset)", biometric_failed: "Biometric failed",
  pin_failed: "Wrong PIN", admin_login_failed: "Admin sign-in failed", danger_code_failed: "Wrong danger code",
  board_login_failed: "Boardroom sign-in failed", rate_limited: "Rate limited", webhook_rejected: "Webhook rejected",
  blocked_request: "Blocked visit", ip_auto_blocked: "IP auto-blocked", ip_blocked_manual: "IP blocked by staff",
  ip_unblocked: "IP unblocked",
}
const SEV_TONE: Record<string, "bad" | "warn" | undefined> = { high: "bad", medium: "warn" }

export default function SecurityCentrePage() {
  const perms = usePermissions()
  const [hours, setHours] = useState(24)
  const [kind, setKind] = useState("")
  const [ip, setIp] = useState("")
  const [blocking, setBlocking] = useState<string | null>(null)
  const summary = useApi<Summary>(["security-summary", hours], "/admin/security/summary", { hours })
  const events = useApi<Event[]>(["security-events", kind, ip], "/admin/security/events", { kind: kind || undefined, ip: ip || undefined, limit: 300 })
  const blocks = useApi<Block[]>(["security-blocks"], "/admin/security/blocks", { active: true })
  const act = useAction([["security-summary"], ["security-events"], ["security-blocks"]])
  const s = summary.data
  const n = (k: string) => s?.byKind[k] ?? 0
  const maxHour = Math.max(1, ...(s?.hourly ?? []).map((h) => h.events))
  const manage = perms.can("security.manage")

  return (
    <Page title="Security Centre" subtitle="Attacks and suspicious activity across BukkaPay, with the visitor's real IP. Block an address or network in one click — payment-provider webhooks are never blocked."
      actions={manage ? <Button onClick={() => setBlocking("")}><ShieldAlert className="w-4 h-4 mr-2" />Block an IP</Button> : undefined}>
      <div className="flex flex-wrap gap-2">
        {[1, 24, 168, 720].map((h) => <Button key={h} size="sm" variant={hours === h ? "default" : "outline"} onClick={() => setHours(h)}>{h === 1 ? "Last hour" : h === 24 ? "24 hours" : h === 168 ? "7 days" : "30 days"}</Button>)}
      </div>
      <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
        <Stat label="High severity" value={s?.high ?? 0} tone={s?.high ? "bad" : "good"} />
        <Stat label="Failed sign-ins" value={n("login_failed") + n("admin_login_failed") + n("board_login_failed")} tone={n("admin_login_failed") ? "bad" : undefined} />
        <Stat label="Wrong PINs / codes" value={n("pin_failed") + n("code_failed") + n("danger_code_failed")} />
        <Stat label="Rate limited" value={n("rate_limited")} />
        <Stat label="Webhooks rejected" value={n("webhook_rejected")} tone={n("webhook_rejected") ? "warn" : undefined} />
        <Stat label="IPs blocked now" value={s?.activeBlocks ?? 0} tone={s?.activeBlocks ? "warn" : undefined} />
      </div>
      {s && <p className="text-xs text-muted-foreground">An IP is blocked automatically for 1 hour after {s.autoBlockAfter} failed sign-in / PIN / code attempts in 15 minutes (24 hours if it happens again the same day).</p>}

      {!!s?.hourly.length && (
        <Section title="Activity">
          <div className="flex items-end gap-0.5 h-28" role="img" aria-label="Security events per hour">
            {s.hourly.map((h) => (
              <div key={h.hour} className="flex-1 flex flex-col justify-end" title={`${new Date(h.hour).toLocaleString()}: ${h.events} events, ${h.high} high`}>
                <div className="bg-destructive/80 rounded-t-sm" style={{ height: `${(100 * h.high) / maxHour}%` }} />
                <div className="bg-violet-500/70" style={{ height: `${(100 * (h.events - h.high)) / maxHour}%` }} />
              </div>
            ))}
          </div>
        </Section>
      )}

      <div className="grid lg:grid-cols-2 gap-6">
        <Section title="Most active IPs">
          <DataTable rows={s?.topIps} loading={summary.isLoading} rowKey={(r) => r.ip} empty="Quiet — nothing suspicious."
            columns={[
              { header: "IP", cell: (r) => <button className="font-mono text-xs underline" onClick={() => setIp(r.ip)}>{r.ip}</button> },
              { header: "Events", className: "text-right tabular-nums", cell: (r) => r.events },
              { header: "Failures", className: "text-right tabular-nums", cell: (r) => <span className={r.failures >= 10 ? "text-destructive font-semibold" : ""}>{r.failures}</span> },
              { header: "", className: "text-right", cell: (r) => manage ? <Button size="sm" variant="outline" onClick={() => setBlocking(r.ip)}>Block</Button> : null },
            ]} />
        </Section>
        <Section title="Blocked now">
          <DataTable rows={blocks.data} loading={blocks.isLoading} rowKey={(b) => b.id} empty="No blocked addresses."
            columns={[
              { header: "Address", cell: (b) => <span className="font-mono text-xs">{b.cidr}</span> },
              { header: "Why", cell: (b) => <span className="text-xs">{b.source === "auto" ? "Automatic: " : ""}{b.reason}</span> },
              { header: "Until", cell: (b) => <span className="text-xs">{b.expiresAt ? when(b.expiresAt) : "Lifted by hand"}</span> },
              { header: "", className: "text-right", cell: (b) => manage ? <Button size="sm" variant="ghost"
                onClick={() => act.mutateAsync({ url: `/admin/security/blocks/${b.id}/lift`, success: `${b.cidr} unblocked` })}>Lift</Button> : null },
            ]} />
        </Section>
      </div>

      <Section title="Events" actions={
        <div className="flex flex-wrap gap-2 items-center">
          <select className="h-9 rounded-md border border-input bg-background px-2 text-sm" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Kind">
            <option value="">All kinds</option>{Object.entries(KIND).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          {ip && <Button size="sm" variant="outline" onClick={() => setIp("")}>IP {ip} ✕</Button>}
        </div>
      }>
        <DataTable rows={events.data} loading={events.isLoading} error={events.error} rowKey={(e) => e.id} empty="No events."
          columns={[
            { header: "When", cell: (e) => when(e.at) },
            { header: "What", cell: (e) => <span className={SEV_TONE[e.severity] === "bad" ? "text-destructive font-semibold" : SEV_TONE[e.severity] === "warn" ? "text-amber-600" : ""}>{KIND[e.kind] ?? e.kind}</span> },
            { header: "IP", cell: (e) => e.ip ? <button className="font-mono text-xs underline" onClick={() => setIp(e.ip!)}>{e.ip}</button> : "—" },
            { header: "Where", cell: (e) => <span className="font-mono text-xs">{e.method ? `${e.method} ` : ""}{e.path ?? ""}{e.status ? ` → ${e.status}` : ""}</span> },
            { header: "Detail", cell: (e) => <span className="text-xs text-muted-foreground">{e.userId ? `user ${e.userId.slice(0, 8)} ` : ""}{Object.entries(e.detail ?? {}).map(([k, v]) => `${k}: ${v}`).join(" · ")}</span> },
            { header: "Severity", cell: (e) => <StatusBadge value={e.severity} /> },
          ]} />
      </Section>

      <FormDialog open={blocking !== null} onOpenChange={(o) => { if (!o) setBlocking(null) }}
        title="Block an IP address or network" description="Blocked visitors get a 'temporarily blocked' message. Payment-provider webhooks are never blocked. You can't block your own connection."
        initial={{ ip: blocking ?? "", hours: "24", reason: "" }} submitLabel="Block" busy={act.isPending}
        fields={[
          { name: "ip", label: "IP or network (e.g. 41.13.9.7 or 41.13.9.0/24)", required: true },
          { name: "hours", label: "For how long", type: "select", options: [
            { value: "1", label: "1 hour" }, { value: "24", label: "24 hours" }, { value: "168", label: "7 days" },
            { value: "720", label: "30 days" }, { value: "", label: "Until lifted" }] },
          { name: "reason", label: "Reason (kept in the log)", type: "textarea", required: true },
        ]}
        onSubmit={async (v: any) => {
          await act.mutateAsync({ url: "/admin/security/blocks", body: { ip: v.ip, reason: v.reason, hours: v.hours ? Number(v.hours) : null }, success: "Blocked" })
          setBlocking(null)
        }} />
    </Page>
  )
}
