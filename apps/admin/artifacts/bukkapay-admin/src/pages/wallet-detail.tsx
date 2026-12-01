import { useState } from "react"
import { Link, useRoute } from "wouter"
import { ArrowLeft, Flag, Lock, ShieldBan, Unlock } from "lucide-react"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Section, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { WalletType } from "@/pages/wallets"

type Wallet = {
  id: string; userId: string; userName: string; userEmail: string; currency: string; balance: string; held: string
  walletType: string | null; status: string; flagged: boolean; frozen: boolean; blocked: boolean; cardStatus: string | null; createdAt: string
}
type Activity = {
  ledgerAccount: { code: string; balance: string } | null
  postings: { reference: string; kind: string; description: string; debit: string; credit: string; postedAt: string; sealed: boolean }[]
  openHolds: { merchant: string | null; amount: string; currency: string; held: string; createdAt: string }[]
  transactions: { title: string; category: string; amount: string; type: string; createdAt: string }[]
}

/** One wallet on its own page: balance, holds, ledger postings, transactions and actions (no stacked popups). */
export default function WalletDetailPage() {
  const [, params] = useRoute("/wallets/:id")
  const id = params?.id ?? ""
  const list = useApi<{ wallets: Wallet[] }>(["wallets", "one", id], "/admin/wallets", { search: id, limit: 1 })
  const activity = useApi<Activity>(["wallet-activity", id], `/admin/wallets/${id}/activity`)
  const act = useAction([["wallets"], ["wallets-overview"], ["wallet-activity", id]])
  const [confirm, setConfirm] = useState<null | "block" | "unblock">(null)
  const w = list.data?.wallets?.[0]
  const a = activity.data

  const back = <Link href="/wallets"><Button variant="outline"><ArrowLeft className="w-4 h-4 mr-2" />All wallets</Button></Link>
  if (list.isLoading) return <Page title="Wallet" actions={back}><p className="text-muted-foreground">Loading…</p></Page>
  if (!w) return <Page title="Wallet not found" actions={back}><p className="text-muted-foreground">This wallet doesn't exist or you can't see it.</p></Page>

  return (
    <Page title={`${w.userName || w.userEmail} · ${w.currency}`} subtitle={`${w.userEmail} · wallet ${w.id}`} actions={back}>
      <div className="flex flex-wrap items-center gap-2">
        <WalletType value={w.walletType} /><StatusBadge value={w.status} />{w.flagged && <StatusBadge value="flagged" />}
        {w.cardStatus && <span className="text-sm text-muted-foreground">Card: <StatusBadge value={w.cardStatus} /></span>}
        <Link href={`/users/${w.userId}`} className="text-sm text-primary underline-offset-2 hover:underline ml-2">Open customer</Link>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <Stat label="Available now" value={money(w.balance, w.currency)} />
        <Stat label="Held (card payments, withdrawals)" value={money(w.held, w.currency)} />
        <Stat label="Ledger account" value={<span className="font-mono text-sm">{a?.ledgerAccount?.code ?? "—"}</span>} />
      </div>

      <Section title="Actions">
        <div className="flex flex-wrap gap-2">
          {w.status === "frozen"
            ? <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/wallets/${w.id}/freeze`, body: { frozen: false }, success: "Wallet unfrozen" })}><Unlock className="w-4 h-4 mr-2" />Unfreeze</Button>
            : w.status === "active" && <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/wallets/${w.id}/freeze`, body: { frozen: true }, success: "Wallet frozen" })}><Lock className="w-4 h-4 mr-2" />Freeze</Button>}
          {w.flagged
            ? <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/wallets/${w.id}/unflag`, success: "Flag removed" })}><Flag className="w-4 h-4 mr-2" />Remove flag</Button>
            : <Button variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/wallets/${w.id}/flag`, success: "Wallet flagged" })}><Flag className="w-4 h-4 mr-2" />Flag for review</Button>}
          {w.status === "blocked"
            ? <Button variant="outline" onClick={() => setConfirm("unblock")}>Unblock…</Button>
            : <Button variant="outline" className="text-destructive" onClick={() => setConfirm("block")}><ShieldBan className="w-4 h-4 mr-2" />Block…</Button>}
        </div>
        {confirm && (
          <div className="mt-3 rounded-xl border border-destructive/30 bg-destructive/5 p-4 text-sm space-y-3">
            <p>{confirm === "block"
              ? "Block this wallet permanently? No money can move in or out until it is unblocked (with approval). You'll be asked for your danger code and a reason."
              : "Unblock this wallet? You'll be asked for your danger code and a reason."}</p>
            <div className="flex gap-2">
              <Button variant="destructive" disabled={act.isPending} onClick={() => act.mutate(
                { method: "patch", url: `/admin/wallets/${w.id}/${confirm}`, success: confirm === "block" ? "Wallet blocked" : "Wallet unblocked" },
                { onSettled: () => setConfirm(null) })}>Yes, {confirm}</Button>
              <Button variant="outline" onClick={() => setConfirm(null)}>Cancel</Button>
            </div>
          </div>
        )}
      </Section>

      <Section title="Open card holds">
        <DataTable rows={a?.openHolds} loading={activity.isLoading} rowKey={(h) => h.createdAt + h.held} empty="No pending card payments."
          columns={[
            { header: "Merchant", cell: (h) => h.merchant || "Card payment" },
            { header: "Card amount", className: "text-right tabular-nums", cell: (h) => money(h.amount, h.currency) },
            { header: "Held on this wallet", className: "text-right tabular-nums", cell: (h) => money(h.held, w.currency) },
            { header: "Since", cell: (h) => when(h.createdAt) },
          ]} />
      </Section>

      <Section title="Ledger postings (newest first)">
        <DataTable rows={a?.postings} loading={activity.isLoading} rowKey={(p) => p.reference} empty="No postings yet."
          columns={[
            { header: "When", cell: (p) => <span className="whitespace-nowrap text-xs">{when(p.postedAt)}</span> },
            { header: "Reference", cell: (p) => <span className="font-mono text-xs">{p.reference}</span> },
            { header: "What", cell: (p) => <div><p>{p.description}</p><p className="text-xs text-muted-foreground">{p.kind.replace(/_/g, " ")}</p></div> },
            { header: "Out", className: "text-right tabular-nums", cell: (p) => Number(p.debit) ? <span className="text-red-600">-{money(p.debit, w.currency)}</span> : "" },
            { header: "In", className: "text-right tabular-nums", cell: (p) => Number(p.credit) ? <span className="text-emerald-600">+{money(p.credit, w.currency)}</span> : "" },
            { header: "Seal", cell: (p) => p.sealed ? <StatusBadge value="ok" /> : <span className="text-xs text-muted-foreground">legacy</span> },
          ]} />
      </Section>

      <Section title="Customer transactions on this wallet">
        <DataTable rows={a?.transactions} loading={activity.isLoading} rowKey={(t) => t.createdAt + t.title} empty="No transactions yet."
          columns={[
            { header: "When", cell: (t) => <span className="whitespace-nowrap text-xs">{when(t.createdAt)}</span> },
            { header: "Title", cell: (t) => t.title },
            { header: "Category", cell: (t) => <span className="capitalize">{t.category.replace(/_/g, " ")}</span> },
            { header: "Amount", className: "text-right tabular-nums", cell: (t) => <span className={t.type === "credit" ? "text-emerald-600" : ""}>{t.type === "credit" ? "+" : "-"}{money(t.amount, w.currency)}</span> },
          ]} />
      </Section>
    </Page>
  )
}
