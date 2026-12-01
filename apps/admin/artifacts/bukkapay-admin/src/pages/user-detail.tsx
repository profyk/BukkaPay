import { useState } from "react"
import { Link, useLocation, useRoute } from "wouter"
import { ArrowLeft, BadgeCheck, Bell, CheckCircle2, ShieldBan, Trash2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { DataTable, Page, Section, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { WalletType } from "@/pages/wallets"
import { countryName, flag } from "@/lib/countries"

type Detail = {
  user: {
    id: string; name: string; email: string; username: string; walletId: string; phone: string | null; verified: boolean
    frozen: boolean; createdAt: string; kycLevel: number | null; accountType: string | null; residenceCountry: string | null
  }
  wallets: { id: string; walletType: string | null; currency: string; title: string; balance: string; held: string; status: string; flagged: boolean }[]
  issuedCards: { id: string; status: string; last4: string | null; network: string; form: string; issuer: string; billingCurrency: string; frozenReason: string | null; controls: Record<string, any>; createdAt: string }[]
  recentTransactions: { id: string; title: string; category: string; amount: string; type: string; createdAt: string; cardId: string | null }[]
}

type Panel = null | "notify" | "delete"

/** One customer on one page: identity, KYC, IB / LB wallets, Visa card, activity and actions — inline, never stacked. */
export default function UserDetailPage() {
  const [, params] = useRoute("/users/:id")
  const [, navigate] = useLocation()
  const id = params?.id ?? ""
  const q = useApi<Detail>(["user-detail", id], `/admin/users/${id}`)
  const act = useAction([["users"], ["user-detail", id]])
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
          <Field k="Phone" v={u.phone || "—"} /><Field k="Wallet ID" v={<span className="font-mono">{u.walletId}</span>} />
          <Field k="Email verified" v={u.verified ? "Yes" : "No"} /><Field k="Customer ID" v={<span className="font-mono text-xs">{u.id}</span>} />
        </div>
      </Section>

      <Section title="Actions">
        <div className="flex flex-wrap gap-2">
          {u.frozen
            ? <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/freeze`, body: { frozen: false }, success: "Unfreeze requested (needs a second admin's approval)" })}><CheckCircle2 className="w-4 h-4 mr-2" />Unfreeze</Button>
            : <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/freeze`, body: { frozen: true }, success: "Account frozen" })}><ShieldBan className="w-4 h-4 mr-2" />Freeze account</Button>}
          <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/users/${u.id}/verify`, body: { verified: !u.verified }, success: u.verified ? "Marked unverified" : "Marked verified" })}>
            <BadgeCheck className="w-4 h-4 mr-2" />{u.verified ? "Mark email unverified" : "Mark email verified"}
          </Button>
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

function Field({ k, v }: { k: string; v: React.ReactNode }) {
  return <div><p className="text-muted-foreground">{k}</p><p className="font-medium break-all">{v}</p></div>
}
