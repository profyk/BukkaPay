"use client"

import { useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { can, useData } from "@/lib/hooks"
import { money, when } from "@/lib/format"
import { Badge, Button, Empty, Field, Input, Modal, Notice, PageHeader, Select, Stat, Table } from "@/components/ui"
import { useMerchant } from "@/components/merchant-context"

type Sub = {
  id: string; status: string; productName: string; planName: string; currency: string; amount: string; every: string
  currentPeriodEnd: string; nextBillingAt: string | null; cancelAtPeriodEnd: boolean; failedAttempts: number
  graceUntil: string | null; createdAt: string; customer: { name: string; email: string }
}

export default function Subscribers() {
  const { id } = useParams<{ id: string }>()
  const merchant = useMerchant()
  const [status, setStatus] = useState("")
  const { data, error, reload } = useData<Sub[]>(`/merchants/${id}/marketplace/subscribers${status ? `?status=${status}` : ""}`)
  const [cancel, setCancel] = useState<Sub | null>(null)
  const [reason, setReason] = useState("")
  const [now, setNow] = useState(false)
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)

  const live = (data ?? []).filter((s) => ["active", "trialing", "past_due"].includes(s.status))
  const failing = live.filter((s) => s.status === "past_due")
  const renewals = live.filter((s) => s.nextBillingAt && !s.cancelAtPeriodEnd)
    .sort((a, b) => a.nextBillingAt!.localeCompare(b.nextBillingAt!)).slice(0, 5)

  const doCancel = async () => {
    setMsg(null)
    try {
      await api(`/merchants/${id}/marketplace/subscriptions/${cancel!.id}/cancel`, { method: "POST", json: { reason, immediately: now } })
      setMsg({ tone: "success", text: "Cancelled. The customer is told and no further payments are taken." })
      setCancel(null); setReason(""); setNow(false); reload()
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }

  const exportCsv = () => {
    const rows = [["customer", "email", "product", "plan", "status", "amount", "currency", "every", "next_billing", "period_end"],
      ...(data ?? []).map((s) => [s.customer.name, s.customer.email, s.productName, s.planName, s.status, s.amount, s.currency, s.every, s.nextBillingAt ?? "", s.currentPeriodEnd])]
    const csv = rows.map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\n")
    const a = document.createElement("a")
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }))
    a.download = "subscribers.csv"
    a.click()
  }

  return (
    <>
      <PageHeader title="Subscribers" subtitle="Customers subscribed to your plans. BukkaPay renews from their wallet under the authorisation they gave, retries failed payments for 7 days, and tells you by webhook."
        actions={<Button variant="secondary" onClick={exportCsv} disabled={!data?.length}>Export CSV</Button>} />
      <div className="grid gap-4 sm:grid-cols-3 mb-6">
        <Stat label="Live subscriptions" value={live.length} />
        <Stat label="Payment failing" value={failing.length} sub="Retried automatically during the grace period" />
        <Stat label="Next renewals" value={renewals.length ? when(renewals[0].nextBillingAt!) : "—"} sub={renewals.map((s) => `${s.customer.name} ${money(s.amount, s.currency)}`).join(" · ")} />
      </div>
      <div className="flex gap-3 items-end mb-4">
        <Field label="Status"><Select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>{["active", "trialing", "past_due", "cancelled", "expired"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}</Select></Field>
      </div>
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {error && <Notice tone="error">{error}</Notice>}
      {!data?.length ? <Empty>No subscribers yet.</Empty> : (
        <Table head={["Customer", "Product", "Amount", "Status", "Next payment", "Since", ""]}>
          {data.map((s) => (
            <tr key={s.id}>
              <td>{s.customer.name}<div className="text-xs text-ink-muted">{s.customer.email}</div></td>
              <td>{s.productName}<div className="text-xs text-ink-muted">{s.planName}</div></td>
              <td>{money(s.amount, s.currency)} <span className="text-xs text-ink-muted">{s.every}</span></td>
              <td><Badge value={s.status} />{s.cancelAtPeriodEnd && <div className="text-xs text-ink-muted">ends {when(s.currentPeriodEnd)}</div>}
                {s.status === "past_due" && <div className="text-xs text-red-600">{s.failedAttempts} failed · grace until {when(s.graceUntil)}</div>}</td>
              <td>{s.nextBillingAt && !s.cancelAtPeriodEnd ? when(s.nextBillingAt) : "—"}</td>
              <td>{when(s.createdAt)}</td>
              <td className="text-right">{["active", "trialing", "past_due"].includes(s.status) && can(merchant?.role, "refund") &&
                <Button variant="ghost" onClick={() => setCancel(s)}>Cancel</Button>}</td>
            </tr>
          ))}
        </Table>
      )}
      <Modal open={!!cancel} title="Cancel subscription" onClose={() => setCancel(null)}>
        <p className="text-sm text-ink-muted mb-3">No further payments will be taken. Refund any unused time from Orders if your terms promise it.</p>
        <Field label="Reason (the customer sees it)"><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <label className="flex items-center gap-2 text-sm mt-3"><input type="checkbox" checked={now} onChange={(e) => setNow(e.target.checked)} />End access now (otherwise at the end of the paid period, {cancel && when(cancel.currentPeriodEnd)})</label>
        <Button variant="danger" className="mt-4" disabled={reason.trim().length < 4} onClick={doCancel}>Cancel subscription</Button>
      </Modal>
    </>
  )
}
