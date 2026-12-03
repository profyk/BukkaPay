import { useState } from "react"
import { Link } from "wouter"
import { MessageSquareText, RefreshCw, Send, Settings2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { DataTable, FormDialog, Page, Pager, Section, Stat, StatusBadge, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

type Overview = {
  configured: boolean; webhookConfigured: boolean; webhookPath: string; apiBaseUrl: string
  account: { username: string | null; credits: number | null }
  config: { enabled: boolean; senderId: string | null; routingGroup: string | null; maxPerUserPerHour: number; maxPerNumberPerDay: number }
  envSender: string | null; envRoutingGroup: string | null
  last24h: { sent: number; delivered: number; failed: number }
  last7d: { sent: number; delivered: number; failed: number; pending: number; deliveryRate: number | null; credits: string; replies: number; byPurpose: Record<string, number> }
  lastReportAt: string | null
  phones: { withNumber: number; verified: number }
}
type Message = {
  id: string; direction: "out" | "in"; userId: string | null; userName: string | null; to: string; from: string | null
  purpose: string; body: string | null; status: string; statusDetail: string | null; error: string | null
  providerMessageId: string | null; credits: string | null; createdAt: string; statusUpdatedAt: string | null; deliveredAt: string | null
}
type Event = {
  id: string; source: string; kind: string; status: string | null; statusDetail: string | null; applied: boolean
  providerMessageId: string | null; messageId: string | null; to: string | null; purpose: string | null; receivedAt: string; payload: any
}
type Paged<T> = { items: T[]; total: number; page: number; pages: number }

const PURPOSE_LABEL: Record<string, string> = {
  phone_verification: "Verification code", contact_change: "Change-request code", phone_changed: "Number changed notice", email_changed: "Email changed notice",
  admin_test: "Admin test", reply: "Reply from customer", general: "General",
}
const STATUSES = ["all", "accepted", "sent", "delivered", "failed", "not_sent", "received"]

/** Text messages through BulkSMS: health, settings, every message and every delivery report. */
export default function SmsPage() {
  const perms = usePermissions()
  const canManage = perms.can("sms.manage")
  const [tab, setTab] = useState<"messages" | "reports" | "replies">("messages")
  const [status, setStatus] = useState("all")
  const [q, setQ] = useState("")
  const [page, setPage] = useState(1)
  const [evPage, setEvPage] = useState(1)
  const [editing, setEditing] = useState(false)
  const [testing, setTesting] = useState(false)
  const [open, setOpen] = useState<Message | null>(null)

  const ov = useApi<Overview>(["sms-overview"], "/admin/sms/overview")
  const msgs = useApi<Paged<Message>>(["sms-messages", tab, status, q, page], "/admin/sms/messages", {
    page, limit: 50, q: q || undefined,
    status: tab === "replies" ? undefined : status === "all" ? undefined : status,
    direction: tab === "replies" ? "in" : undefined,
  })
  const events = useApi<Paged<Event>>(["sms-events", evPage], "/admin/sms/events", { page: evPage, limit: 50 })
  const act = useAction([["sms-overview"], ["sms-messages"], ["sms-events"]])
  const o = ov.data

  const health = !o ? null
    : !o.configured ? { tone: "bad" as const, text: "BulkSMS isn't connected: set BULKSMS_TOKEN_ID and BULKSMS_TOKEN_SECRET on the API (Railway)." }
    : !o.config.enabled ? { tone: "bad" as const, text: "Texts are paused. Customers can't receive verification codes until you resume." }
    : !o.webhookConfigured ? { tone: "warn" as const, text: "Delivery reports aren't set up: set BULKSMS_WEBHOOK_SECRET and add the webhook in BulkSMS (below). Until then, use Refresh on a message." }
    : null

  return (
    <Page
      title="SMS (BulkSMS)"
      subtitle="Every text BukkaPay sends or receives through BulkSMS, its delivery report, and the settings. One-time codes are never stored or shown."
      actions={canManage ? <>
        <Button variant="outline" onClick={() => setTesting(true)}><Send className="w-4 h-4 mr-2" />Send a test</Button>
        <Button onClick={() => setEditing(true)} disabled={!o}><Settings2 className="w-4 h-4 mr-2" />Settings</Button>
      </> : undefined}
    >
      {health && (
        <div className={`rounded-xl border p-4 text-sm ${health.tone === "bad" ? "border-destructive/40 bg-destructive/5 text-destructive" : "border-amber-400/50 bg-amber-50 text-amber-800 dark:bg-amber-950/30 dark:text-amber-300"}`}>
          {health.text}
        </div>
      )}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <Stat label="BulkSMS credits" value={o?.account.credits != null ? Number(o.account.credits).toLocaleString() : "—"}
          tone={o?.account.credits != null && o.account.credits < 100 ? "warn" : undefined} />
        <Stat label="Sent (24 h)" value={o ? `${o.last24h.sent}` : "—"} />
        <Stat label="Delivery rate (7 days)" value={o?.last7d.deliveryRate != null ? `${o.last7d.deliveryRate}%` : "—"}
          tone={o?.last7d.deliveryRate != null ? (o.last7d.deliveryRate < 85 ? "bad" : o.last7d.deliveryRate < 95 ? "warn" : "good") : undefined} />
        <Stat label="Failed (24 h)" value={o ? `${o.last24h.failed}` : "—"} tone={o && o.last24h.failed > 0 ? "bad" : undefined} />
        <Stat label="Sent (7 days)" value={o ? `${o.last7d.sent} · ${o.last7d.pending} awaiting report` : "—"} />
        <Stat label="Credits used (7 days)" value={o ? o.last7d.credits : "—"} />
        <Stat label="Replies (7 days)" value={o ? `${o.last7d.replies}` : "—"} />
        <Stat label="Verified numbers" value={o ? `${o.phones.verified} of ${o.phones.withNumber}` : "—"} />
      </div>

      <Section title="Connection & settings">
        {o && (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-sm">
            <Field k="BulkSMS account" v={o.configured ? (o.account.username || "Connected") : "Not connected"} />
            <Field k="Texts" v={o.config.enabled ? <span className="text-emerald-600 font-semibold">On</span> : <span className="text-destructive font-semibold">Paused</span>} />
            <Field k="Sender" v={o.config.senderId || o.envSender || "BulkSMS reply number (customers can reply)"} />
            <Field k="Routing group" v={o.config.routingGroup || o.envRoutingGroup || "Account default"} />
            <Field k="Code limits" v={`${o.config.maxPerUserPerHour} per account per hour · ${o.config.maxPerNumberPerDay} per number per day`} />
            <Field k="Last delivery report" v={o.lastReportAt ? when(o.lastReportAt) : "None received yet"} />
            <div className="md:col-span-2 rounded-lg bg-muted/50 p-3">
              <p className="font-semibold">Delivery-report webhook</p>
              <p className="text-muted-foreground mt-1">In BulkSMS → Settings → Webhooks, add a webhook for <b>sent</b> and <b>received</b> messages, URL:</p>
              <p className="font-mono text-xs break-all mt-1">{o.apiBaseUrl.replace(/\/$/, "")}{o.webhookPath}</p>
              <p className="text-xs text-muted-foreground mt-1">Replace the last part with the value of BULKSMS_WEBHOOK_SECRET (a long random string). Status: {o.webhookConfigured ? "secret set" : "secret not set"}.</p>
            </div>
          </div>
        )}
      </Section>

      <div className="flex flex-wrap gap-2 items-center">
        {(["messages", "reports", "replies"] as const).map((t) => (
          <Button key={t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => { setTab(t); setPage(1) }}>
            {t === "messages" ? "Messages" : t === "reports" ? "Delivery reports" : "Replies"}
          </Button>
        ))}
      </div>

      {tab !== "reports" ? (
        <Section title={tab === "replies" ? "Replies from customers" : "Messages"}>
          <div className="flex flex-wrap gap-2 mb-3">
            <Input className="max-w-xs" placeholder="Number, name, email or BulkSMS ID" value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
            {tab === "messages" && STATUSES.map((s) => (
              <Button key={s} size="sm" variant={status === s ? "default" : "outline"} onClick={() => { setStatus(s); setPage(1) }}>{s.replace(/_/g, " ")}</Button>
            ))}
          </div>
          <DataTable rows={msgs.data?.items} loading={msgs.isLoading} error={msgs.error} rowKey={(m) => m.id}
            empty={tab === "replies" ? "No replies yet." : "No messages yet."} onRowClick={(m) => setOpen(m)}
            columns={[
              { header: "When", cell: (m) => <span className="text-xs whitespace-nowrap">{when(m.createdAt)}</span> },
              { header: tab === "replies" ? "From" : "To", cell: (m) => <span className="font-mono text-xs">{m.direction === "in" ? m.from : m.to}</span> },
              { header: "Customer", cell: (m) => m.userId ? <Link href={`/users/${m.userId}`}><span className="text-primary hover:underline" onClick={(e) => e.stopPropagation()}>{m.userName || "Open"}</span></Link> : "—" },
              { header: "What", cell: (m) => <span>{PURPOSE_LABEL[m.purpose] ?? m.purpose}</span> },
              ...(tab === "replies" ? [{ header: "Message", cell: (m: Message) => <span className="text-sm">{m.body}</span> }] : []),
              { header: "Status", cell: (m) => <div><StatusBadge value={m.status} />{(m.error || m.statusDetail) && m.status !== "delivered" && <p className="text-xs text-muted-foreground max-w-[220px] truncate">{m.error || m.statusDetail}</p>}</div> },
              { header: "Credits", className: "text-right tabular-nums", cell: (m) => m.credits ?? "—" },
              { header: "", className: "text-right", cell: (m) => m.direction === "out" && m.providerMessageId && !["delivered", "failed"].includes(m.status)
                  ? <Button size="sm" variant="outline" disabled={act.isPending} onClick={(e) => { e.stopPropagation(); act.mutate({ url: `/admin/sms/messages/${m.id}/refresh`, success: "Status updated from BulkSMS" }) }}><RefreshCw className="w-3.5 h-3.5 mr-1" />Refresh</Button>
                  : null },
            ]} />
          {msgs.data && msgs.data.pages > 1 && <Pager page={page} pages={msgs.data.pages} total={msgs.data.total} onPage={setPage} />}
        </Section>
      ) : (
        <Section title="Delivery reports (webhook and look-ups)">
          <DataTable rows={events.data?.items} loading={events.isLoading} error={events.error} rowKey={(e) => e.id}
            empty="No reports yet. They arrive once the BulkSMS webhook is set up."
            columns={[
              { header: "Received", cell: (e) => <span className="text-xs whitespace-nowrap">{when(e.receivedAt)}</span> },
              { header: "Source", cell: (e) => e.source === "webhook" ? "Webhook" : "Look-up" },
              { header: "Kind", cell: (e) => e.kind === "unknown" ? <span className="text-amber-600">Unknown message</span> : e.kind },
              { header: "To", cell: (e) => <span className="font-mono text-xs">{e.to ?? "—"}</span> },
              { header: "Status", cell: (e) => <div>{e.status ? <StatusBadge value={e.status} /> : "—"}{e.statusDetail && <p className="text-xs text-muted-foreground">{e.statusDetail}</p>}</div> },
              { header: "Applied", cell: (e) => e.applied ? "Yes" : <span className="text-muted-foreground">No (older or repeat)</span> },
              { header: "BulkSMS ID", cell: (e) => <span className="font-mono text-xs">{e.providerMessageId ?? "—"}</span> },
            ]} />
          {events.data && events.data.pages > 1 && <Pager page={evPage} pages={events.data.pages} total={events.data.total} onPage={setEvPage} />}
        </Section>
      )}

      {open && (
        <Section title={`${open.direction === "in" ? "Reply" : "Message"} details`}
          actions={<Button size="sm" variant="outline" onClick={() => setOpen(null)}>Close</Button>}>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 text-sm">
            <Field k="What" v={PURPOSE_LABEL[open.purpose] ?? open.purpose} />
            <Field k={open.direction === "in" ? "From" : "To"} v={<span className="font-mono">{open.direction === "in" ? open.from : open.to}</span>} />
            <Field k="Status" v={<span><StatusBadge value={open.status} /> {open.statusDetail}</span>} />
            <Field k="Created" v={when(open.createdAt)} />
            <Field k="Last status change" v={open.statusUpdatedAt ? when(open.statusUpdatedAt) : "—"} />
            <Field k="Delivered" v={open.deliveredAt ? when(open.deliveredAt) : "—"} />
            <Field k="BulkSMS ID" v={<span className="font-mono text-xs">{open.providerMessageId ?? "— (never accepted)"}</span>} />
            <Field k="Credits" v={open.credits ?? "—"} />
            <Field k="Sender" v={open.from ?? "BulkSMS reply number"} />
            {open.error && <div className="sm:col-span-2 lg:col-span-3"><Field k="Error" v={<span className="text-destructive">{open.error}</span>} /></div>}
            <div className="sm:col-span-2 lg:col-span-3">
              <Field k="Text" v={open.body ?? <span className="text-muted-foreground">Not stored: it contained a one-time code.</span>} />
            </div>
          </div>
        </Section>
      )}

      {o && (
        <FormDialog open={editing} onOpenChange={setEditing} title="SMS settings"
          description="Saving asks for your danger code and a reason: pausing texts stops every verification code."
          initial={{
            enabled: o.config.enabled, senderId: o.config.senderId ?? "", routingGroup: o.config.routingGroup ?? "",
            maxPerUserPerHour: String(o.config.maxPerUserPerHour), maxPerNumberPerDay: String(o.config.maxPerNumberPerDay),
          }}
          fields={[
            { name: "enabled", label: "Texts on", type: "checkbox", help: "Off = no SMS at all (pause during an incident or a cost spike)." },
            { name: "senderId", label: "Sender ID", placeholder: o.envSender || "Empty = BulkSMS reply number", help: "Up to 11 letters/digits. Must be approved by BulkSMS for each country, or messages fail." },
            { name: "routingGroup", label: "Routing group", type: "select", options: [{ value: "ECONOMY", label: "Economy" }, { value: "STANDARD", label: "Standard" }, { value: "PREMIUM", label: "Premium (best delivery for codes)" }], help: "Empty = account default." },
            { name: "maxPerUserPerHour", label: "Codes per account per hour", type: "number" },
            { name: "maxPerNumberPerDay", label: "Codes per number per day", type: "number" },
          ]}
          busy={act.isPending}
          onSubmit={(v) => act.mutateAsync({
            method: "put", url: "/admin/sms/settings", success: "SMS settings saved",
            body: { enabled: !!v.enabled, senderId: v.senderId ?? "", routingGroup: v.routingGroup ?? "",
                    maxPerUserPerHour: Number(v.maxPerUserPerHour), maxPerNumberPerDay: Number(v.maxPerNumberPerDay) },
          }).catch(() => {})} />
      )}

      <FormDialog open={testing} onOpenChange={setTesting} title="Send a test SMS"
        description="Sends one real text through BulkSMS (uses credits). Then watch its status in Messages."
        fields={[
          { name: "to", label: "Number (international)", placeholder: "+27821234567", required: true },
          { name: "message", label: "Message (optional)", type: "textarea", placeholder: "BukkaPay test message: SMS delivery is working." },
        ]}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: "/admin/sms/test", body: { to: v.to, message: v.message || undefined }, success: "Test SMS sent" }).catch(() => {})} />

      <p className="text-xs text-muted-foreground flex items-center gap-1"><MessageSquareText className="w-3.5 h-3.5" />Customers confirm their numbers in the app; only confirmed numbers can be paid by number.</p>
    </Page>
  )
}

function Field({ k, v }: { k: string; v: React.ReactNode }) {
  return <div><p className="text-muted-foreground">{k}</p><p className="font-medium break-all">{v}</p></div>
}
