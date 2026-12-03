import { useState } from "react"
import { Link, useLocation, useRoute } from "wouter"
import { ArrowLeft, BadgeCheck, Bell, CheckCircle2, MessageSquareText, PhoneOff, ShieldBan, SquarePen, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { DataTable, FormDialog, Page, Section, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"
import { WalletType } from "@/pages/wallets"
import { countryName, flag } from "@/lib/countries"

type Detail = {
  user: {
    id: string; name: string; email: string; username: string; walletId: string; phone: string | null; phoneVerified: boolean; verified: boolean
    frozen: boolean; createdAt: string; kycLevel: number | null; accountType: string | null; residenceCountry: string | null
  }
  wallets: { id: string; walletType: string | null; currency: string; title: string; balance: string; held: string; status: string; flagged: boolean }[]
  issuedCards: { id: string; status: string; last4: string | null; network: string; form: string; issuer: string; billingCurrency: string; frozenReason: string | null; controls: Record<string, any>; createdAt: string }[]
  recentTransactions: { id: string; title: string; category: string; amount: string; type: string; createdAt: string; cardId: string | null }[]
}

type Panel = null | "notify" | "delete" | "release"
export type ContactChange = {
  id: string; userId: string; userName?: string; userEmail?: string; kind: "email" | "phone"; status: string
  oldValue: string | null; newValue: string; oldChannel: string; oldDestination: string; initiatedBy: string
  adminId: string | null; adminNote: string | null; ip: string | null; failureReason: string | null; attempts: number
  createdAt: string; expiresAt: string; completedAt: string | null; cancelledAt: string | null; cancelledBy: string | null
}
type Sms = { id: string; direction: string; purpose: string; to: string; from: string | null; status: string; statusDetail: string | null; error: string | null; createdAt: string; body: string | null }

/** One customer on one page: identity, KYC, IB / LB wallets, Visa card, activity and actions — inline, never stacked. */
export default function UserDetailPage() {
  const [, params] = useRoute("/users/:id")
  const [, navigate] = useLocation()
  const id = params?.id ?? ""
  const q = useApi<Detail>(["user-detail", id], `/admin/users/${id}`)
  const act = useAction([["users"], ["user-detail", id], ["user-sms", id]])
  const perms = usePermissions()
  const sms = useApi<{ items: Sms[] }>(["user-sms", id], "/admin/sms/messages", { userId: id, limit: 10 })
  const [openingChange, setOpeningChange] = useState(false)
  const changes = useApi<{ items: ContactChange[] }>(["user-contact-changes", id], "/admin/contact-changes", { userId: id, limit: 20 })
  const changeAct = useAction([["user-contact-changes", id], ["contact-changes"]])
  const [panel, setPanel] = useState<Panel>(null)
  const [note, setNote] = useState({ type: "info", title: "", message: "" })
  const d = q.data
  const u = d?.user
  const back = <Link href="/users"><Button variant="outline"><ArrowLeft className="w-4 h-4 mr-2" />All users</Button></Link>

  if (q.isLoading) return <Page title="Customer" actions={back}><p className="text-muted-foreground">Loading…</p></Page>
  if (!u) return <Page title="Customer not found" actions={back}><p className="text-muted-foreground">This account doesn't exist, was deleted, or is outside your country scope.</p></Page>
  const walletCcy = Object.fromEntries((d?.wallets ?? []).map((w) => [w.id, w.currency]))

  return (
    <Page title={u.name || u.email} subtitle={`${u.email} · @${u.username || "—"} · joined ${when(u.createdAt)}`} actions={back}>
      <div className="flex flex-wrap gap-2 items-center">
        <StatusBadge value={u.frozen ? "frozen" : "active"} />
        <span className="capitalize rounded-md bg-muted px-2 py-0.5 text-xs font-semibold">{u.accountType ?? "personal"}</span>
        <span className={`inline-flex items-center gap-1 text-sm ${(u.kycLevel ?? 0) >= 2 ? "text-emerald-600" : "text-muted-foreground"}`}>
          {(u.kycLevel ?? 0) >= 2 && <BadgeCheck className="w-4 h-4" />}KYC level {u.kycLevel ?? 0}
        </span>
        {u.residenceCountry && <span className="text-sm text-muted-foreground">{flag(u.residenceCountry)} {countryName(u.residenceCountry)}</span>}
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {(d?.wallets ?? []).map((w) => (
          <Link key={w.id} href={`/wallets/${w.id}`}>
            <div className="cursor-pointer"><Stat label={`${w.walletType === "core_usd" ? "IB" : w.walletType === "local_sub" ? "LB" : "Wallet"} · ${w.currency}`}
              value={<div><div>{money(w.balance, w.currency)}</div>{Number(w.held) > 0 && <div className="text-xs font-normal text-muted-foreground">+ {money(w.held, w.currency)} held</div>}</div>} /></div>
          </Link>
        ))}
      </div>

      <Section title="Details">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-sm">
          <Field k="Mobile number" v={u.phone ? <span>{u.phone} <Verified ok={u.phoneVerified} /></span> : "—"} />
          <Field k="Email" v={<span>{u.email} <Verified ok={u.verified} /></span>} />
          <Field k="Wallet ID" v={<span className="font-mono">{u.walletId}</span>} />
          <Field k="Customer ID" v={<span className="font-mono text-xs">{u.id}</span>} />
        </div>
      </Section>

      <Section title="Actions">
        <div className="flex flex-wrap gap-2">
          {u.frozen
            ? <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/freeze`, body: { frozen: false }, success: "Unfreeze requested (needs a second admin's approval)" })}><CheckCircle2 className="w-4 h-4 mr-2" />Unfreeze</Button>
            : <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/freeze`, body: { frozen: true }, success: "Account frozen" })}><ShieldBan className="w-4 h-4 mr-2" />Freeze account</Button>}
          {/* Only the customer can confirm an email (code). Admins may only withdraw a confirmation. */}
          {u.verified && (
            <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/verify`, body: { verified: false }, success: "Email marked unconfirmed: the customer confirms it with a code at next sign-in" })}>
              <BadgeCheck className="w-4 h-4 mr-2" />Mark email unconfirmed
            </Button>
          )}
          <Button variant="outline" onClick={() => setOpeningChange(true)}><SquarePen className="w-4 h-4 mr-2" />Open change request…</Button>
          {u.phoneVerified && <Button variant={panel === "release" ? "default" : "outline"} onClick={() => setPanel(panel === "release" ? null : "release")}><PhoneOff className="w-4 h-4 mr-2" />Release number…</Button>}
          <Button variant={panel === "notify" ? "default" : "outline"} onClick={() => setPanel(panel === "notify" ? null : "notify")}><Bell className="w-4 h-4 mr-2" />Send notification</Button>
          <Button variant="outline" className="text-destructive" onClick={() => setPanel(panel === "delete" ? null : "delete")}><Trash2 className="w-4 h-4 mr-2" />Delete…</Button>
        </div>

        {panel === "notify" && (
          <div className="mt-4 rounded-xl border p-4 space-y-3 max-w-xl">
            <Select value={note.type} onValueChange={(v) => setNote((n) => ({ ...n, type: v }))}>
              <SelectTrigger className="w-40" aria-label="Type"><SelectValue /></SelectTrigger>
              <SelectContent>{["info", "success", "warning", "alert"].map((t) => <SelectItem key={t} value={t} className="capitalize">{t}</SelectItem>)}</SelectContent>
            </Select>
            <Input placeholder="Title" value={note.title} onChange={(e) => setNote((n) => ({ ...n, title: e.target.value }))} />
            <Textarea placeholder="Message (also sent as a push notification)" rows={3} value={note.message} onChange={(e) => setNote((n) => ({ ...n, message: e.target.value }))} />
            <div className="flex gap-2">
              <Button disabled={!note.title || !note.message || act.isPending} onClick={() => act.mutate(
                { url: `/admin/users/${u.id}/notify`, body: note, success: "Notification sent" },
                { onSuccess: () => { setNote({ type: "info", title: "", message: "" }); setPanel(null) } })}>Send</Button>
              <Button variant="outline" onClick={() => setPanel(null)}>Cancel</Button>
            </div>
          </div>
        )}
        {panel === "release" && (
          <div className="mt-4 rounded-xl border p-4 text-sm space-y-3 max-w-xl">
            <p>Release <b>{u.phone}</b>? Use this when the customer lost the number and the SIM now belongs to someone else. The number stays on the account but stops counting as verified: nobody can pay this account by it, and its new owner can verify it on their own account. You'll be asked for your danger code and a reason.</p>
            <div className="flex gap-2">
              <Button disabled={act.isPending} onClick={() => act.mutate(
                { url: `/admin/users/${u.id}/phone/release`, success: "Number released" }, { onSettled: () => setPanel(null) })}>Yes, release it</Button>
              <Button variant="outline" onClick={() => setPanel(null)}>Cancel</Button>
            </div>
          </div>
        )}
        {panel === "delete" && (
          <div className="mt-4 rounded-xl border border-destructive/30 bg-destructive/5 p-4 text-sm space-y-3 max-w-xl">
            <p>Delete <b>{u.email}</b>? Accounts that hold money or have money history can't be deleted; the API will refuse and explain. You'll be asked for your danger code and a reason.</p>
            <div className="flex gap-2">
              <Button variant="destructive" disabled={act.isPending} onClick={() => act.mutate(
                { method: "delete", url: `/admin/users/${u.id}`, success: "Account deleted" },
                { onSuccess: () => navigate("/users"), onSettled: () => setPanel(null) })}>Yes, delete</Button>
              <Button variant="outline" onClick={() => setPanel(null)}>Cancel</Button>
            </div>
          </div>
        )}
      </Section>

      {perms.can("sms.view") && (
        <Section title="Text messages" actions={<Link href="/sms"><span className="text-sm text-primary inline-flex items-center gap-1 cursor-pointer"><MessageSquareText className="w-4 h-4" />All SMS</span></Link>}>
          <DataTable rows={sms.data?.items} loading={sms.isLoading} rowKey={(m) => m.id} empty="No texts to or from this customer."
            columns={[
              { header: "When", cell: (m) => <span className="text-xs whitespace-nowrap">{when(m.createdAt)}</span> },
              { header: "What", cell: (m) => m.direction === "in" ? `Reply: ${m.body ?? ""}` : m.purpose.replace(/_/g, " ") },
              { header: "Number", cell: (m) => <span className="font-mono text-xs">{m.direction === "in" ? m.from : m.to}</span> },
              { header: "Status", cell: (m) => <div><StatusBadge value={m.status} />{(m.error || (m.status !== "delivered" && m.statusDetail)) && <p className="text-xs text-muted-foreground">{m.error || m.statusDetail}</p>}</div> },
            ]} />
        </Section>
      )}

      <Section title="Email & number changes">
        <p className="text-sm text-muted-foreground mb-3">
          Admins never change a customer's email or mobile number. A change happens only when the customer enters, in the app,
          the code sent to their current contact and the code sent to the new one, with their password or PIN. You can open a
          request for them, resend its codes or cancel it — you never see a code.
        </p>
        <DataTable rows={changes.data?.items} loading={changes.isLoading} rowKey={(c) => c.id} empty="No change requests."
          columns={[
            { header: "Opened", cell: (c) => <span className="text-xs whitespace-nowrap">{when(c.createdAt)}</span> },
            { header: "Change", cell: (c) => <div><p className="capitalize">{c.kind === "phone" ? "Mobile number" : "Email"}</p><p className="text-xs text-muted-foreground font-mono">{c.oldValue ?? "—"} → {c.newValue}</p></div> },
            { header: "By", cell: (c) => <span className="text-xs">{c.initiatedBy === "admin" ? `Support${c.adminNote ? ` · ${c.adminNote}` : ""}` : "Customer"}{c.ip ? <span className="block text-muted-foreground">{c.ip}</span> : null}</span> },
            { header: "Proof sent to", cell: (c) => <span className="text-xs">{c.oldDestination} ({c.oldChannel}) + new</span> },
            { header: "Status", cell: (c) => <div><StatusBadge value={c.status} />{(c.failureReason || c.cancelledBy) && <p className="text-xs text-muted-foreground">{c.failureReason ?? `cancelled by ${c.cancelledBy}`}</p>}<p className="text-xs text-muted-foreground">{c.attempts} wrong {c.attempts === 1 ? "try" : "tries"}</p></div> },
            { header: "", className: "text-right whitespace-nowrap", cell: (c) => c.status === "pending" ? (
              <div className="flex gap-1 justify-end">
                <Button size="sm" variant="outline" disabled={changeAct.isPending} onClick={() => changeAct.mutate({ url: `/admin/contact-changes/${c.id}/resend`, body: { side: "old" }, success: "Code resent to the current contact" })}>Resend current</Button>
                <Button size="sm" variant="outline" disabled={changeAct.isPending} onClick={() => changeAct.mutate({ url: `/admin/contact-changes/${c.id}/resend`, body: { side: "new" }, success: "Code resent to the new contact" })}>Resend new</Button>
                <Button size="sm" variant="outline" className="text-destructive" disabled={changeAct.isPending} onClick={() => changeAct.mutate({ url: `/admin/contact-changes/${c.id}/cancel`, body: { reason: "Cancelled by support" }, success: "Request cancelled" })}>Cancel</Button>
              </div>) : null },
          ]} />
      </Section>

      <FormDialog open={openingChange} onOpenChange={setOpeningChange} title="Open a change request for the customer"
        description="Codes go to the customer's current contact and to the new one. The customer finishes it in the app (Profile) with both codes and their password or PIN. Never ask the customer to read a code to you."
        initial={{ kind: "phone", oldValue: "", newValue: "", note: "" }}
        fields={[
          { name: "kind", label: "What changes", type: "select", required: true, options: [{ value: "phone", label: "Mobile number" }, { value: "email", label: "Email address" }] },
          { name: "oldValue", label: "Current value (as the customer tells you)", placeholder: "Must match the account exactly; empty if they have no number", help: "Type what the customer tells you: it must match the account, or the request is refused." },
          { name: "newValue", label: "New value", required: true, placeholder: "name@example.com / 082 123 4567" },
          { name: "note", label: "Note (ticket / reason)", placeholder: "e.g. SUP-1234, customer called from …" },
        ]}
        busy={changeAct.isPending}
        onSubmit={(v) => changeAct.mutateAsync({ url: `/admin/users/${u.id}/contact-change`, success: "Request opened: the customer finishes it in the app",
          body: { kind: v.kind || "phone", oldValue: v.oldValue || "", newValue: v.newValue, note: v.note || undefined } }).catch(() => {})} />

      <Section title="Visa card">
        <DataTable rows={d?.issuedCards} rowKey={(c) => c.id} empty="No card yet."
          columns={[
            { header: "Card", cell: (c) => <span>{c.network?.toUpperCase()} •••• {c.last4 ?? "—"} <span className="text-xs text-muted-foreground">({c.form}, {c.issuer})</span></span> },
            { header: "Billing", cell: (c) => c.billingCurrency },
            { header: "Status", cell: (c) => <div><StatusBadge value={c.status} />{c.frozenReason && <p className="text-xs text-muted-foreground">{c.frozenReason.replace(/_/g, " ")}</p>}</div> },
            { header: "Routing", cell: (c) => <span className="text-xs">{c.controls?.priority === "usd_first" ? "USD first" : "Local first"} · auto-FX {c.controls?.auto_fx === false ? "off" : "on"}</span> },
            { header: "Online", cell: (c) => c.controls?.online === false ? "Blocked" : "On" },
            { header: "Since", cell: (c) => <span className="text-xs">{when(c.createdAt)}</span> },
          ]} />
      </Section>

      <Section title="Recent activity">
        <DataTable rows={d?.recentTransactions} rowKey={(t) => t.id} empty="No activity yet."
          columns={[
            { header: "When", cell: (t) => <span className="text-xs whitespace-nowrap">{when(t.createdAt)}</span> },
            { header: "What", cell: (t) => <div><p>{t.title}</p><p className="text-xs text-muted-foreground capitalize">{(t.category || "").replace(/_/g, " ")}</p></div> },
            { header: "Amount", className: "text-right tabular-nums", cell: (t) => <span className={t.type === "credit" ? "text-emerald-600" : ""}>{t.type === "credit" ? "+" : "-"}{money(t.amount, t.cardId ? walletCcy[t.cardId] : null)}</span> },
          ]} />
      </Section>
    </Page>
  )
}

function Verified({ ok }: { ok: boolean }) {
  return ok
    ? <span className="ml-1 rounded bg-emerald-100 px-1.5 py-0.5 text-xs font-semibold text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-300">verified</span>
    : <span className="ml-1 rounded bg-amber-100 px-1.5 py-0.5 text-xs font-semibold text-amber-700 dark:bg-amber-900/40 dark:text-amber-300">not verified</span>
}

function Field({ k, v }: { k: string; v: React.ReactNode }) {
  return <div><p className="text-muted-foreground">{k}</p><p className="font-medium break-all">{v}</p></div>
}
