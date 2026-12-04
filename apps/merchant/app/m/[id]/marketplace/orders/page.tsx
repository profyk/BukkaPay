"use client"

import { useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { can, useData } from "@/lib/hooks"
import { money, when } from "@/lib/format"
import { Badge, Button, Empty, Field, Input, Modal, Notice, PageHeader, Select, Table } from "@/components/ui"
import { useMerchant } from "@/components/merchant-context"

type RefundRequest = { id: string; orderId: string; orderReference: string; amount: string; currency: string; reason: string; status: string; withinPolicy: boolean; createdAt: string }
type Order = {
  id: string; reference: string; kind: string; status: string; currency: string; amount: string; fee: string; net: string
  product: { name: string | null }; plan: { name: string } | null; fulfilmentStatus: string; createdAt: string
  customer: { name: string | null; email: string | null }; refundReason: string | null; delivered: string | null; refundedAmount: string
}
const KIND: Record<string, string> = { purchase: "Purchase", subscription_start: "New subscription", subscription_renewal: "Renewal" }

export default function MarketplaceOrders() {
  const { id } = useParams<{ id: string }>()
  const merchant = useMerchant()
  const [status, setStatus] = useState("")
  const [page, setPage] = useState(1)
  const { data, error, reload } = useData<{ items: Order[]; total: number; pages: number }>(
    `/merchants/${id}/marketplace/orders?page=${page}${status ? `&status=${status}` : ""}`)
  const requests = useData<RefundRequest[]>(`/merchants/${id}/marketplace/refund-requests?status=open`)
  const [deciding, setDeciding] = useState<{ r: RefundRequest; approve: boolean } | null>(null)
  const [amount, setAmount] = useState("")
  const [deliver, setDeliver] = useState<Order | null>(null)
  const [refund, setRefund] = useState<Order | null>(null)
  const [text, setText] = useState("")
  const [pin, setPin] = useState("")
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); setDeliver(null); setRefund(null); setDeciding(null); setText(""); setPin(""); setAmount(""); reload(); requests.reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }

  return (
    <>
      <PageHeader title="Marketplace orders" subtitle="Every marketplace payment, with BukkaPay's fee and your net. An order exists only once the money has moved on BukkaPay's ledger." />
      <div className="flex gap-3 items-end mb-4">
        <Field label="Status"><Select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}><option value="">All</option><option value="paid">Paid</option><option value="refunded">Refunded</option></Select></Field>
      </div>
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {error && <Notice tone="error">{error}</Notice>}
      {!!requests.data?.length && (
        <div className="mb-6">
          <h2 className="font-semibold mb-2">Refund requests waiting for you</h2>
          <p className="text-sm text-ink-muted mb-2">Reply within 5 days; unanswered requests go to BukkaPay support, who may decide them.</p>
          <Table head={["Asked", "Order", "Amount", "Reason", ""]}>
            {requests.data.map((r) => (
              <tr key={r.id}>
                <td className="whitespace-nowrap">{when(r.createdAt)}</td>
                <td className="font-mono text-xs">{r.orderReference}{r.withinPolicy ? "" : <div className="text-amber-700">outside your refund window</div>}</td>
                <td>{money(r.amount, r.currency)}</td>
                <td className="max-w-xs text-sm">{r.reason}</td>
                <td className="text-right whitespace-nowrap">{can(merchant?.role, "refund") && <>
                  <Button onClick={() => { setAmount(r.amount); setPin(""); setText(""); setDeciding({ r, approve: true }) }}>Refund</Button>{" "}
                  <Button variant="ghost" onClick={() => { setText(""); setDeciding({ r, approve: false }) }}>Decline</Button></>}</td>
              </tr>))}
          </Table>
        </div>
      )}
      {!data?.items.length ? <Empty>No orders yet.</Empty> : (
        <Table head={["When", "Order", "Customer", "Amount", "Fee", "Net", "Status", "Delivery", ""]}>
          {data.items.map((o) => (
            <tr key={o.id}>
              <td className="whitespace-nowrap">{when(o.createdAt)}</td>
              <td><b>{o.product.name}</b><div className="text-xs text-ink-muted">{KIND[o.kind] ?? o.kind} · {o.plan?.name} · {o.reference}</div></td>
              <td>{o.customer.name}<div className="text-xs text-ink-muted">{o.customer.email}</div></td>
              <td>{money(o.amount, o.currency)}</td><td>{money(o.fee, o.currency)}</td><td>{money(o.net, o.currency)}</td>
              <td><Badge value={o.status} />{o.refundReason && <div className="text-xs text-ink-muted">{o.refundReason}</div>}</td>
              <td><Badge value={o.fulfilmentStatus} /></td>
              <td className="whitespace-nowrap text-right">
                {o.status === "paid" && o.fulfilmentStatus !== "delivered" && can(merchant?.role, "collect") &&
                  <Button variant="secondary" onClick={() => { setText(""); setDeliver(o) }}>Deliver</Button>}{" "}
                {o.status === "paid" && can(merchant?.role, "refund") &&
                  <Button variant="ghost" onClick={() => { setText(""); setPin(""); setAmount(""); setRefund(o) }}>Refund</Button>}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {data && data.pages > 1 && (
        <div className="mt-4 flex gap-2 items-center text-sm">
          <Button variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
          <span>Page {page} of {data.pages}</span>
          <Button variant="secondary" disabled={page >= data.pages} onClick={() => setPage(page + 1)}>Next</Button>
        </div>
      )}

      <Modal open={!!deliver} title={`Deliver ${deliver?.reference ?? ""}`} onClose={() => setDeliver(null)}>
        <p className="text-sm text-ink-muted mb-3">What the buyer receives: an https:// link, a licence key or instructions. Only the buyer sees it, in their purchases.</p>
        <Field label="Delivery"><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
        <Button className="mt-4" disabled={text.trim().length < 4} onClick={() => run(() => api(`/merchants/${id}/marketplace/orders/${deliver!.id}/fulfil`, { method: "POST", json: { delivery: text } }), "Delivered. The buyer can see it now.")}>Deliver</Button>
      </Modal>

      <Modal open={!!refund} title={`Refund ${refund?.reference ?? ""}`} onClose={() => setRefund(null)}>
        <p className="text-sm text-ink-muted mb-3">Refund all or part of it ({refund && money(Number(refund.amount) - Number(refund.refundedAmount), refund.currency)} left). Your balance pays your share; BukkaPay returns the matching part of its fee.</p>
        <Field label="Amount (empty = all that's left)"><Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
        <Field label="Reason (the buyer sees it)"><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
        <Field label="Your PIN"><Input type="password" inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
        <Button variant="danger" className="mt-4" disabled={text.trim().length < 4 || pin.length < 4} onClick={() => run(() => api(`/merchants/${id}/marketplace/orders/${refund!.id}/refund`, { method: "POST", json: { reason: text, pin, amount: amount || undefined } }), "Refunded.")}>Refund</Button>
      </Modal>
      <Modal open={!!deciding} title={deciding?.approve ? `Refund ${deciding.r.orderReference}` : `Decline ${deciding?.r.orderReference ?? ""}`} onClose={() => setDeciding(null)}>
        {deciding?.approve ? <div className="grid gap-3">
          <Field label={`Amount (up to ${deciding.r.amount})`}><Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
          <Field label="Note to the customer (optional)"><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
          <Field label="Your PIN"><Input type="password" inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
          <Button disabled={pin.length < 4} onClick={() => run(() => api(`/merchants/${id}/marketplace/refund-requests/${deciding.r.id}/approve`, { method: "POST", json: { pin, amount, response: text || undefined } }), "Refunded.")}>Refund</Button>
        </div> : deciding && <div className="grid gap-3">
          <Field label="Why (the customer sees it; at least 10 characters)"><Input value={text} onChange={(e) => setText(e.target.value)} /></Field>
          <Button variant="danger" disabled={text.trim().length < 10} onClick={() => run(() => api(`/merchants/${id}/marketplace/refund-requests/${deciding.r.id}/decline`, { method: "POST", json: { response: text } }), "Declined.")}>Decline</Button>
        </div>}
      </Modal>
    </>
  )
}
