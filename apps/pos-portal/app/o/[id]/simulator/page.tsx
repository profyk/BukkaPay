"use client"

/** POS simulator — a supermarket till against the BukkaPay SANDBOX. It uses a sandbox test key you paste (kept in this
 *  tab's memory only, never stored), exactly as a POS would: create the payment, show the dynamic QR, follow the
 *  status, retry with the same Idempotency-Key, cancel, refund. Pay the QR with the BukkaPay app signed in to a
 *  sandbox customer account. Production keys must never be pasted into a browser, so the simulator is sandbox-only. */
import { useEffect, useRef, useState } from "react"
import { useParams } from "next/navigation"
import { QrImage } from "@/components/QrImage"
import { Badge, Button, Card, Field, Input, Notice, PageHeader, Select, Table } from "@/components/ui"
import { SANDBOX_APP_URL, api, getEnv, idempotencyKey, sandboxAvailable } from "@/lib/api"
import { when } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Store = { code: string; name: string; terminals: { code: string; status: string }[] }
type Tx = { transactionId: string; status: string; amount: string; currency: string; merchantReference: string
  expiresAt: string; qrPayload?: string; paidAt: string | null; refundedAmount: string; netAmount: string | null }
type Delivery = { id: string; type: string; status: string; createdAt: string; payload: any; lastStatusCode: number | null }
type Log = { at: string; text: string; tone?: "ok" | "err" }

export default function Simulator() {
  const { id } = useParams<{ id: string }>()
  const [env, setEnvState] = useState("production")
  useEffect(() => setEnvState(getEnv()), [])
  const pos = useData<{ stores: Store[] }>(env === "sandbox" ? `/merchants/${id}/pos` : null)
  const deliveries = useData<Delivery[]>(env === "sandbox" ? `/merchants/${id}/developer/deliveries` : null)
  const [key, setKey] = useState("")
  const [form, setForm] = useState({ store: "", till: "", amount: "149.99", currency: "ZAR", ref: `SIM-${Date.now().toString().slice(-6)}` })
  const [tx, setTx] = useState<Tx | null>(null)
  const [log, setLog] = useState<Log[]>([])
  const [now, setNow] = useState(Date.now())
  const last = useRef<{ body: unknown; idem: string } | null>(null)

  const add = (text: string, tone?: Log["tone"]) => setLog((l) => [{ at: new Date().toISOString(), text, tone }, ...l].slice(0, 50))
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])

  // Follow the payment like a POS would (status API), until it leaves the payable states.
  useEffect(() => {
    if (!tx || !["qr_generated", "pending_customer"].includes(tx.status)) return
    const t = setInterval(async () => {
      try {
        const s = await api<Tx>(`/pos/transactions/${tx.transactionId}`, { apiKey: key })
        if (s.status !== tx.status) { add(`Status → ${s.status}`, s.status === "successful" ? "ok" : undefined); deliveries.reload() }
        setTx((cur) => ({ ...(cur as Tx), ...s }))
      } catch (e: any) { add(`Status check failed: ${e.message}`, "err") }
    }, 2000)
    return () => clearInterval(t)
  }, [tx?.transactionId, tx?.status, key])

  if (env !== "sandbox") {
    return (
      <>
        <PageHeader title="POS simulator" subtitle="Sandbox only." />
        <Notice tone="info">
          The simulator runs against the BukkaPay sandbox with test keys — no real money. Production keys belong only on
          your POS server, never in a browser. {sandboxAvailable() ? "Switch to Sandbox at the top of the page." : "The sandbox environment hasn't been deployed yet."}
        </Notice>
      </>
    )
  }

  const stores = pos.data?.stores ?? []
  const tills = stores.find((s) => s.code === form.store)?.terminals.filter((t) => t.status === "active") ?? []
  const send = async (body: unknown, idem: string, label: string) => {
    try {
      const r = await api<Tx>("/pos/transactions", { method: "POST", json: body, apiKey: key, headers: { "Idempotency-Key": idem } })
      add(`${label}: ${r.transactionId} (${r.status})`, "ok")
      setTx(r)
    } catch (e: any) { add(`${label} refused: ${e.message}`, "err") }
  }
  const create = () => {
    const body = { storeId: form.store, terminalId: form.till, merchantReference: form.ref, amount: form.amount, currency: form.currency,
                   description: "Simulator basket", timestamp: new Date().toISOString() }
    last.current = { body, idem: idempotencyKey() }
    send(body, last.current.idem, "Payment requested")
    setForm((f) => ({ ...f, ref: `SIM-${Date.now().toString().slice(-6)}` }))
  }
  const call = async (label: string, fn: () => Promise<any>) => {
    try { const r = await fn(); add(`${label}: ${r.status ?? "ok"}${r.failureReason ? ` — ${r.failureReason}` : ""}`, "ok"); return r }
    catch (e: any) { add(`${label} refused: ${e.message}`, "err") }
  }
  const secondsLeft = tx ? Math.max(0, Math.floor((new Date(tx.expiresAt).getTime() - now) / 1000)) : 0
  const mine = (deliveries.data ?? []).filter((d) => tx && d.payload?.transactionId === tx.transactionId)

  return (
    <>
      <PageHeader title="POS simulator" subtitle="A checkout till against the sandbox. Pay the QR with the BukkaPay app signed in to a sandbox customer." />
      <Notice tone="info">Test customer: create one at <a className="underline" href={SANDBOX_APP_URL} target="_blank" rel="noreferrer">{SANDBOX_APP_URL.replace("https://", "")}</a> (codes are 000000),
        then Add money → any amount → Simulate paid.</Notice>
      <Card>
        <Field label="Sandbox test key (bkp_…) — kept in this tab only">
          <Input type="password" value={key} onChange={(e) => setKey(e.target.value.trim())} placeholder="bkp_xxxxxxxxxxxx_…" />
        </Field>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <Field label="Store"><Select value={form.store} onChange={(e) => setForm({ ...form, store: e.target.value, till: "" })}>
            <option value="">Choose</option>{stores.map((s) => <option key={s.code} value={s.code}>{s.name} ({s.code})</option>)}</Select></Field>
          <Field label="Till"><Select value={form.till} onChange={(e) => setForm({ ...form, till: e.target.value })}>
            <option value="">Choose</option>{tills.map((t) => <option key={t.code} value={t.code}>{t.code}</option>)}</Select></Field>
          <Field label="Amount"><Input value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></Field>
          <Field label="Currency"><Input value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} /></Field>
          <Field label="Sale reference"><Input value={form.ref} onChange={(e) => setForm({ ...form, ref: e.target.value })} /></Field>
          <Button disabled={!key || !form.store || !form.till} onClick={create}>Charge with BukkaPay</Button>
        </div>
        {!stores.length && <p className="mt-2 text-sm text-ink-muted">Add a store and till first (Stores & tills).</p>}
      </Card>

      {tx && (
        <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
          <Card>
            <p className="text-center text-xs font-bold tracking-widest text-amber-700">SANDBOX TILL · {form.store} / {form.till}</p>
            <p className="mt-2 text-center text-3xl font-bold">{tx.currency} {tx.amount}</p>
            <div className="mt-3 flex justify-center">
              {tx.qrPayload && ["qr_generated", "pending_customer"].includes(tx.status)
                ? <QrImage value={tx.qrPayload} size={240} label="BukkaPay checkout QR" />
                : <div className="flex h-60 w-60 items-center justify-center rounded-xl bg-surface text-lg font-semibold">
                    {tx.status === "successful" ? "PAID ✓" : tx.status.toUpperCase()}</div>}
            </div>
            <p className="mt-3 text-center text-sm"><Badge value={tx.status} /></p>
            {["qr_generated", "pending_customer"].includes(tx.status) && <p className="mt-1 text-center text-xs text-ink-muted">Expires in {secondsLeft}s</p>}
            {tx.qrPayload && ["qr_generated", "pending_customer"].includes(tx.status) && (
              <p className="mt-2 text-center text-xs">Scan with the sandbox app on your phone, or{" "}
                <a className="font-semibold underline" target="_blank" rel="noreferrer"
                  href={`${SANDBOX_APP_URL}/pos-pay?payload=${encodeURIComponent(tx.qrPayload)}`}>pay it in the sandbox app here</a>
                {" "}(sign in there as a test customer first).</p>)}
            <div className="mt-4 grid gap-2">
              <Button variant="secondary" disabled={!last.current} onClick={() => last.current && send(last.current.body, last.current.idem, "Retried (same Idempotency-Key)")}>Retry same request</Button>
              <Button variant="secondary" onClick={() => call("QR fetched again", () => api(`/pos/transactions/${tx.transactionId}/qr`, { method: "POST", apiKey: key }))}>Fetch QR again</Button>
              <Button variant="secondary" onClick={() => call("Cancel", async () => { const r = await api<Tx>(`/pos/transactions/${tx.transactionId}/cancel`, { method: "POST", apiKey: key }); setTx({ ...tx, ...r }); return r })}>Cancel payment</Button>
              <Button variant="secondary" disabled={!["successful", "partially_refunded"].includes(tx.status)}
                onClick={() => call("Refund", () => api(`/pos/refunds`, { method: "POST", apiKey: key, json: { transactionId: tx.transactionId, reason: "Simulator" } }))}>Refund in full</Button>
            </div>
          </Card>
          <div className="space-y-6">
            <Card>
              <p className="mb-2 font-semibold">Till log</p>
              <ul className="max-h-64 space-y-1 overflow-auto text-xs">
                {log.map((l, i) => <li key={i} className={l.tone === "err" ? "text-red-600" : l.tone === "ok" ? "text-emerald-700" : ""}>{when(l.at)} · {l.text}</li>)}
              </ul>
            </Card>
            <Card>
              <div className="flex items-center justify-between"><p className="font-semibold">Webhooks for this payment</p>
                <Button variant="ghost" onClick={() => deliveries.reload()}>Refresh</Button></div>
              {mine.length ? (
                <Table head={["When", "Event", "Delivery", "Response"]}>
                  {mine.map((d) => <tr key={d.id} className="border-t"><td className="p-2 text-xs">{when(d.createdAt)}</td><td className="p-2 font-mono text-xs">{d.type}</td>
                    <td className="p-2"><Badge value={d.status} /></td><td className="p-2 text-xs">{d.lastStatusCode ?? "—"}</td></tr>)}
                </Table>) : <p className="text-sm text-ink-muted">None yet — add a webhook endpoint (Webhooks) to receive pos.* events.</p>}
            </Card>
          </div>
        </div>
      )}
    </>
  )
}
