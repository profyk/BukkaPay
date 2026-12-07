"use client"

/** POS Connect: accept BukkaPay wallets at your own tills. Your POS asks BukkaPay for a payment (API key with the
 *  pos: scopes, from Developers), shows the one-time QR, the customer scans it with the BukkaPay app, and your POS
 *  is told by signed webhook (or the status API). Merchant-presented dynamic QR only. */
import { useState } from "react"
import { useParams } from "next/navigation"
import Link from "next/link"
import { api } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Stat, Table } from "@/components/ui"

type Terminal = { id: string; code: string; label: string | null; status: string; lastSeenAt: string | null }
type Store = { id: string; code: string; name: string; city: string | null; status: string; terminals: Terminal[] }
type Integration = { id: string; status: string; posVendor: string | null; allowedCurrencies: string[]; qrTtlSeconds: number
  perPaymentLimit: string | null; dailyLimit: string | null; statusReason: string | null }
type Overview = { integration: Integration | null; stores: Store[]; webhookEvents: string[] }
type Tx = { transactionId: string; merchantReference: string; status: string; mode: string; amount: string; currency: string
  storeId: string | null; terminalId: string | null; paidAt: string | null; createdAt: string; merchantFee: string
  netAmount: string | null; refundedAmount: string }
type Refund = { refundId: string; transactionId: string | null; amount: string; currency: string; status: string; failureReason: string | null; createdAt: string }
type Day = { date: string; currency: string; payments: number; gross: string; fees: string; refunds: string; net: string }

const iso = (d: Date) => d.toISOString().slice(0, 10)

export default function PosConnectPage() {
  const { id } = useParams<{ id: string }>()
  const { data, error, reload } = useData<Overview>(`/merchants/${id}/pos`)
  const [status, setStatus] = useState("")
  const txs = useData<{ transactions: Tx[]; refunds: Refund[] }>(`/merchants/${id}/pos/transactions${status ? `?status=${status}` : ""}`)
  const [period, setPeriod] = useState({ start: iso(new Date(Date.now() - 6 * 864e5)), end: iso(new Date()) })
  const settlement = useData<{ days: Day[]; note: string }>(`/merchants/${id}/pos/settlement?period_start=${period.start}&period_end=${period.end}`)
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const [store, setStore] = useState({ code: "", name: "", city: "" })
  const [vendor, setVendor] = useState("")
  const [till, setTill] = useState<{ storeId: string; code: string; label: string } | null>(null)
  const [refund, setRefund] = useState<{ tx: Tx; amount: string; reason: string; pin: string } | null>(null)

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload(); txs.reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const integ = data?.integration
  const paid = txs.data?.transactions.filter((t) => ["successful", "partially_refunded", "refunded"].includes(t.status) && t.mode === "live") ?? []

  return (
    <div className="space-y-6">
      <PageHeader title="POS Connect" subtitle="Accept BukkaPay at your tills: your POS shows a one-time QR, customers scan it with the BukkaPay app and pay from their wallet." />
      {error && <Notice tone="error">{error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}

      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <p className="font-semibold">Integration</p>
          {integ ? <Badge value={integ.status} /> : <span className="text-sm text-gray-500">Not set up</span>}
          {integ?.statusReason && <span className="text-sm text-gray-500">— {integ.statusReason}</span>}
        </div>
        {!integ || integ.status === "rejected" ? (
          <div className="mt-3 flex flex-wrap gap-2 items-end">
            <Field label="Your POS system (vendor / product)"><Input value={vendor} onChange={(e) => setVendor(e.target.value)} placeholder="e.g. in-house, vendor name" /></Field>
            <Button onClick={() => run(() => api(`/merchants/${id}/pos/apply`, { method: "POST", json: {
              posVendor: vendor || null, currencies: [] } }),
              "Application sent — BukkaPay reviews it before live payments are enabled")}>Apply for POS Connect</Button>
          </div>
        ) : (
          <p className="mt-2 text-sm text-gray-600">
            Currencies {integ.allowedCurrencies.join(", ")} · QR valid {integ.qrTtlSeconds}s
            {integ.perPaymentLimit ? ` · max ${integ.perPaymentLimit} per payment` : ""}{integ.dailyLimit ? ` · ${integ.dailyLimit} a day` : ""}.
            {integ.status === "pending_approval" && " Until approval, test with a sandbox (test) API key."}
          </p>
        )}
        <p className="mt-2 text-sm text-gray-600">
          API keys with the <code>pos:read</code>, <code>pos:write</code> and <code>pos:refund</code> scopes, webhook endpoints and
          delivery history are under <Link className="underline" href={`/m/${id}/developers`}>Developers</Link>. Webhook events: {data?.webhookEvents.join(", ")}.
        </p>
      </Card>

      <Card>
        <p className="font-semibold mb-3">Stores and tills</p>
        {data?.stores.length ? (
          <Table head={["Store", "Code", "Tills", "Status", ""]}>
            {data.stores.map((s) => (
              <tr key={s.id} className="border-t align-top">
                <td className="p-2">{s.name}<div className="text-xs text-gray-500">{s.city}</div></td>
                <td className="p-2 font-mono text-xs">{s.code}</td>
                <td className="p-2 text-xs">{s.terminals.map((t) => (
                  <div key={t.id} className="flex items-center gap-2">
                    <span className="font-mono">{t.code}</span>{t.label && <span>{t.label}</span>}<Badge value={t.status} />
                    <span className="text-gray-500">{t.lastSeenAt ? `last used ${when(t.lastSeenAt)}` : "not used yet"}</span>
                    <button className="underline" onClick={() => run(() => api(`/merchants/${id}/pos/terminals/${t.id}`, { method: "PATCH",
                      json: { status: t.status === "active" ? "suspended" : "active" } }), "Till updated")}>{t.status === "active" ? "Suspend" : "Activate"}</button>
                  </div>))}</td>
                <td className="p-2"><Badge value={s.status} /></td>
                <td className="p-2"><Button variant="secondary" onClick={() => setTill({ storeId: s.id, code: "", label: "" })}>Add till</Button></td>
              </tr>))}
          </Table>
        ) : <Empty>No stores yet. Add each store with the code your POS uses for it.</Empty>}
        <div className="mt-3 flex flex-wrap gap-2 items-end">
          <Field label="Store code (as in your POS)"><Input value={store.code} onChange={(e) => setStore({ ...store, code: e.target.value })} /></Field>
          <Field label="Store name"><Input value={store.name} onChange={(e) => setStore({ ...store, name: e.target.value })} /></Field>
          <Field label="City"><Input value={store.city} onChange={(e) => setStore({ ...store, city: e.target.value })} /></Field>
          <Button disabled={!store.code || !store.name} onClick={() => run(async () => {
            await api(`/merchants/${id}/pos/stores`, { method: "POST", json: store }); setStore({ code: "", name: "", city: "" })
          }, "Store added")}>Add store</Button>
        </div>
      </Card>

      <div className="grid gap-3 sm:grid-cols-3">
        <Stat label="Paid (this list)" value={paid.length} />
        <Stat label="Waiting for the customer" value={txs.data?.transactions.filter((t) => ["qr_generated", "pending_customer"].includes(t.status)).length ?? 0} />
        <Stat label="Refunds" value={txs.data?.refunds.length ?? 0} />
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <p className="font-semibold mr-2">Payments</p>
          {["", "successful", "pending_customer", "expired", "cancelled", "refunded"].map((s) => (
            <Button key={s || "all"} variant={status === s ? "primary" : "secondary"} onClick={() => setStatus(s)}>{s || "all"}</Button>))}
        </div>
        {txs.data?.transactions.length ? (
          <Table head={["When", "Reference", "Store / till", "Amount", "Net", "Status", ""]}>
            {txs.data.transactions.map((t) => (
              <tr key={t.transactionId} className="border-t">
                <td className="p-2 text-xs">{when(t.paidAt ?? t.createdAt)}{t.mode === "test" && <span className="ml-1 text-amber-700 font-semibold">SANDBOX</span>}</td>
                <td className="p-2 text-xs"><span className="font-mono">{t.transactionId}</span><div>{t.merchantReference}</div></td>
                <td className="p-2 text-xs">{t.storeId} / {t.terminalId}</td>
                <td className="p-2">{t.currency} {t.amount}</td>
                <td className="p-2 text-xs">{t.netAmount ? `${t.currency} ${t.netAmount}` : "—"}{Number(t.refundedAmount) > 0 && <div>refunded {t.refundedAmount}</div>}</td>
                <td className="p-2"><Badge value={t.status} /></td>
                <td className="p-2">{["successful", "partially_refunded"].includes(t.status) && (
                  <Button variant="secondary" onClick={() => setRefund({ tx: t, amount: "", reason: "", pin: "" })}>Refund</Button>)}</td>
              </tr>))}
          </Table>
        ) : <Empty>No POS payments yet.</Empty>}
      </Card>

      <Card>
        <div className="flex flex-wrap items-end gap-2 mb-3">
          <p className="font-semibold mr-2">Settlement report</p>
          <Field label="From"><Input type="date" value={period.start} onChange={(e) => setPeriod({ ...period, start: e.target.value })} /></Field>
          <Field label="To"><Input type="date" value={period.end} onChange={(e) => setPeriod({ ...period, end: e.target.value })} /></Field>
        </div>
        {settlement.data?.days.length ? (
          <Table head={["Date", "Currency", "Payments", "Gross", "Fees", "Refunds", "Net to balance"]}>
            {settlement.data.days.map((d) => (
              <tr key={d.date + d.currency} className="border-t">
                <td className="p-2">{d.date}</td><td className="p-2">{d.currency}</td><td className="p-2">{d.payments}</td>
                <td className="p-2">{d.gross}</td><td className="p-2">{d.fees}</td><td className="p-2">{d.refunds}</td><td className="p-2 font-semibold">{d.net}</td>
              </tr>))}
          </Table>
        ) : <Empty>No live POS payments in this period.</Empty>}
        {settlement.data && <p className="mt-2 text-xs text-gray-500">{settlement.data.note}</p>}
      </Card>

      <Modal open={!!till} title="Add a till" onClose={() => setTill(null)}>
        {till && <div className="space-y-3">
          <Field label="Till code (as in your POS)"><Input value={till.code} onChange={(e) => setTill({ ...till, code: e.target.value })} /></Field>
          <Field label="Label (optional)"><Input value={till.label} onChange={(e) => setTill({ ...till, label: e.target.value })} /></Field>
          <Button disabled={!till.code} onClick={() => run(async () => {
            await api(`/merchants/${id}/pos/stores/${till.storeId}/terminals`, { method: "POST", json: { code: till.code, label: till.label || null } }); setTill(null)
          }, "Till added")}>Add till</Button>
        </div>}
      </Modal>
      <Modal open={!!refund} title="Refund a POS payment" onClose={() => setRefund(null)}>
        {refund && <div className="space-y-3">
          <p className="text-sm">{refund.tx.transactionId} · {refund.tx.currency} {refund.tx.amount} (refunded {refund.tx.refundedAmount}). Paid from your BukkaPay balance back to the customer&apos;s wallet; fees aren&apos;t returned.</p>
          <Field label="Amount (blank = everything left)"><Input value={refund.amount} onChange={(e) => setRefund({ ...refund, amount: e.target.value })} /></Field>
          <Field label="Reason"><Input value={refund.reason} onChange={(e) => setRefund({ ...refund, reason: e.target.value })} /></Field>
          <Field label="Your PIN"><Input type="password" inputMode="numeric" value={refund.pin} onChange={(e) => setRefund({ ...refund, pin: e.target.value })} /></Field>
          <Button disabled={refund.pin.length < 4} onClick={() => run(async () => {
            const r = await api<Refund>(`/merchants/${id}/pos/refunds`, { method: "POST", json: { transactionId: refund.tx.transactionId,
              amount: refund.amount || null, reason: refund.reason || null, pin: refund.pin } })
            setRefund(null)
            if (r.status !== "successful") throw new Error(r.failureReason || "Refund failed")
          }, "Refund sent to the customer")}>Refund</Button>
        </div>}
      </Modal>
    </div>
  )
}
