"use client"

import { useParams } from "next/navigation"
import { useState } from "react"
import { CopyButton } from "@/components/copy-button"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Table } from "@/components/ui"
import { api } from "@/lib/api"
import { when } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Portal = { endpoints: { id: string; url: string; events: string[]; active: boolean }[]; events: string[] }
type Delivery = { id: string; eventId: string; type: string; status: string; attempts: number; lastStatusCode: number | null
  lastError: string | null; createdAt: string; deliveredAt: string | null; lastAttemptAt: string | null; payload: unknown }

export default function Webhooks() {
  const { id } = useParams<{ id: string }>()
  const portal = useData<Portal>(`/merchants/${id}/developer`)
  const deliveries = useData<Delivery[]>(`/merchants/${id}/developer/deliveries`)
  const [url, setUrl] = useState("")
  const [posOnly, setPosOnly] = useState(true)
  const [secret, setSecret] = useState<string | null>(null)
  const [show, setShow] = useState<Delivery | null>(null)
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const posEvents = (portal.data?.events ?? []).filter((e) => e.startsWith("pos."))

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setMsg(null)
    try { await fn(); if (ok) setMsg({ tone: "success", text: ok }); portal.reload(); deliveries.reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  return (
    <>
      <PageHeader title="Webhooks" subtitle="BukkaPay tells your POS about payments by signed HTTPS POST. Verify every message before marking a sale paid." />
      {portal.error && <Notice tone="error">{portal.error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Endpoint URL (https)"><Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://pos.example.com/bukkapay/webhook" /></Field>
          <label className="flex items-center gap-1 text-sm"><input type="checkbox" checked={posOnly} onChange={(e) => setPosOnly(e.target.checked)} /> POS events only</label>
          <Button disabled={!url.startsWith("https://")} onClick={() => run(async () => {
            const r = await api<{ secret?: string }>(`/merchants/${id}/webhooks`, { method: "POST", json: { url, events: posOnly ? posEvents : [] } })
            if (r?.secret) setSecret(r.secret)
            setUrl("")
          }, "Endpoint added")}>Add endpoint</Button>
        </div>
        <p className="mt-2 text-xs text-ink-muted">Events: {posEvents.join(", ")}. Header <code>X-BukkaPay-Signature: t=&lt;unix&gt;,v1=&lt;hex&gt;</code> =
          HMAC-SHA256(secret, "&lt;t&gt;.&lt;raw body&gt;"). Reject if the signature doesn&apos;t match or t is older than 5 minutes; de-duplicate on the event id.</p>
      </Card>
      <Card>
        {portal.data?.endpoints.length ? (
          <Table head={["Endpoint", "Events", "Status", ""]}>
            {portal.data.endpoints.map((e) => (
              <tr key={e.id} className="border-t">
                <td className="p-2 text-xs break-all">{e.url}</td>
                <td className="p-2 text-xs">{e.events.length ? e.events.join(", ") : "all events"}</td>
                <td className="p-2"><Badge value={e.active ? "active" : "disabled"} /></td>
                <td className="p-2"><div className="flex gap-1">
                  <Button variant="secondary" onClick={() => run(() => api(`/merchants/${id}/developer/webhooks/${e.id}/test`, { method: "POST" }), "Test event queued")}>Send test</Button>
                  <Button variant="danger" onClick={() => run(() => api(`/merchants/${id}/webhooks/${e.id}`, { method: "DELETE" }), "Endpoint removed")}>Remove</Button></div></td>
              </tr>))}
          </Table>
        ) : <Empty>No endpoints yet.</Empty>}
      </Card>
      <Card>
        <p className="mb-3 font-semibold">Delivery history</p>
        {deliveries.data?.length ? (
          <Table head={["When", "Event", "Status", "Attempts", "Last response", ""]}>
            {deliveries.data.map((d) => (
              <tr key={d.id} className="border-t">
                <td className="p-2 text-xs">{when(d.createdAt)}</td>
                <td className="p-2 text-xs"><span className="font-mono">{d.type}</span><div className="text-ink-muted">{d.eventId}</div></td>
                <td className="p-2"><Badge value={d.status} /></td>
                <td className="p-2 text-xs">{d.attempts}</td>
                <td className="p-2 text-xs">{d.lastStatusCode ?? "—"}{d.lastError ? ` · ${d.lastError}` : ""}</td>
                <td className="p-2"><div className="flex gap-1">
                  <Button variant="ghost" onClick={() => setShow(d)}>Payload</Button>
                  <Button variant="secondary" onClick={() => run(() => api(`/merchants/${id}/developer/deliveries/${d.id}/replay`, { method: "POST" }), "Replayed (same event id)")}>Replay</Button></div></td>
              </tr>))}
          </Table>
        ) : <Empty>No deliveries yet.</Empty>}
      </Card>
      <Modal open={!!secret} title="Signing secret" onClose={() => setSecret(null)}>
        {secret && <div className="space-y-3"><Notice tone="warn">Store this secret on your POS server: it is shown once.</Notice>
          <p className="break-all rounded-xl bg-surface p-3 font-mono text-sm">{secret}</p><CopyButton text={secret} /></div>}
      </Modal>
      <Modal open={!!show} title={show?.type ?? ""} onClose={() => setShow(null)}>
        <pre className="max-h-96 overflow-auto rounded-xl bg-surface p-3 text-xs">{JSON.stringify(show?.payload, null, 2)}</pre>
      </Modal>
    </>
  )
}
