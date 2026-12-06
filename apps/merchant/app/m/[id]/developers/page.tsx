"use client"

import { useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Select, Stat, Table } from "@/components/ui"
import { CopyButton } from "@/components/copy-button"

type Key = { id: string; prefix: string; label: string | null; mode: string; scopes: string[]; createdAt: string; revokedAt: string | null; expiresAt: string | null; lastUsedAt: string | null }
type Endpoint = { id: string; url: string; events: string[]; active: boolean }
type Portal = {
  scopes: { scope: string; description: string }[]; events: string[]; testKeysAvailable: boolean; apiBaseUrl: string
  keys: Key[]; endpoints: Endpoint[]
  usage: { days: { day: string; requests: number; errors: number }[]; recent: { at: string; method: string; path: string; status: number; ms: number; key: string | null }[] }
}
type Delivery = { id: string; eventId: string; type: string; status: string; attempts: number; lastStatusCode: number | null; lastError: string | null; url: string | null; createdAt: string; deliveredAt: string | null; replayOf: string | null; payload: any }

export default function DevelopersPage() {
  const { id } = useParams<{ id: string }>()
  const { data: p, error, reload } = useData<Portal>(`/merchants/${id}/developer`)
  const [dStatus, setDStatus] = useState("")
  const deliveries = useData<Delivery[]>(`/merchants/${id}/developer/deliveries${dStatus ? `?status=${dStatus}` : ""}`)
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)
  const [newKey, setNewKey] = useState<{ open: boolean; label: string; mode: string; scopes: string[] }>({ open: false, label: "", mode: "live", scopes: ["checkout:read", "checkout:write"] })
  const [shown, setShown] = useState<{ title: string; value: string; note: string } | null>(null)
  const [hook, setHook] = useState<{ url: string; events: string[] }>({ url: "", events: [] })
  const [payload, setPayload] = useState<Delivery | null>(null)

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setMsg(null)
    try { await fn(); if (ok) setMsg({ tone: "success", text: ok }); reload(); deliveries.reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const total = (p?.usage.days ?? []).reduce((a, d) => a + d.requests, 0)
  const errors = (p?.usage.days ?? []).reduce((a, d) => a + d.errors, 0)

  return (
    <>
      <PageHeader title="Developers" subtitle="Connect your website or app to BukkaPay: checkout links, marketplace orders, subscriptions and refunds through the API, and signed webhooks for every event. Keep API keys on your server — never in a browser or mobile app." />
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {error && <Notice tone="error">{error}</Notice>}

      {p && <div className="grid gap-4 sm:grid-cols-3 mb-6">
        <Stat label="API requests (30 days)" value={total.toLocaleString()} sub={`${errors} errors`} />
        <Stat label="Active keys" value={p.keys.filter((k) => !k.revokedAt).length} />
        <Stat label="Webhook endpoints" value={p.endpoints.filter((e) => e.active).length} sub={p.apiBaseUrl} />
      </div>}

      <Card className="mb-6">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">API keys</h2>
          <Button onClick={() => setNewKey({ ...newKey, open: true })}>New key</Button>
        </div>
        {!p?.keys.length ? <Empty>No keys yet.</Empty> : (
          <Table head={["Key", "Mode", "Scopes", "Last used", "Status", ""]}>
            {p.keys.map((k) => (
              <tr key={k.id}>
                <td><span className="font-mono text-xs">bkp_{k.prefix}_…</span><div className="text-xs text-ink-muted">{k.label ?? "—"} · {when(k.createdAt)}</div></td>
                <td><Badge value={k.mode} /></td>
                <td className="text-xs max-w-xs">{k.scopes.join(", ")}</td>
                <td className="text-xs">{k.lastUsedAt ? when(k.lastUsedAt) : "never"}</td>
                <td><Badge value={k.revokedAt ? "revoked" : k.expiresAt ? "expiring" : "active"} />{k.expiresAt && !k.revokedAt && <div className="text-xs text-ink-muted">until {when(k.expiresAt)}</div>}</td>
                <td className="text-right whitespace-nowrap">{!k.revokedAt && <>
                  <Button variant="secondary" onClick={() => run(async () => { const r = await api<{ key: string; note: string }>(`/merchants/${id}/developer/keys/${k.id}/rotate`, { method: "POST" }); setShown({ title: "New key (rotated)", value: r.key, note: r.note }) })}>Rotate</Button>{" "}
                  <Button variant="ghost" onClick={() => run(() => api(`/merchants/${id}/api-keys/${k.id}`, { method: "DELETE" }), "Key revoked. It stops working now.")}>Revoke</Button></>}</td>
              </tr>
            ))}
          </Table>
        )}
      </Card>

      <Card className="mb-6">
        <h2 className="font-semibold mb-3">Webhooks</h2>
        <p className="text-sm text-ink-muted mb-3">BukkaPay POSTs JSON <code>{"{ id, type, data }"}</code> signed with <code>X-BukkaPay-Signature: t=&lt;unix&gt;,v1=HMAC-SHA256(secret, "&lt;t&gt;.&lt;body&gt;")</code>. Verify it, reject old timestamps, and process each event <code>id</code> once — retries and replays reuse it.</p>
        <div className="grid sm:grid-cols-[1fr_auto] gap-3 items-end">
          <Field label="Endpoint URL (https)"><Input value={hook.url} onChange={(e) => setHook({ ...hook, url: e.target.value })} placeholder="https://example.com/bukkapay/webhooks" /></Field>
          <Button disabled={!hook.url.startsWith("https://")} onClick={() => run(async () => {
            const r = await api<{ secret: string }>(`/merchants/${id}/webhooks`, { method: "POST", json: hook })
            setShown({ title: "Webhook signing secret", value: r.secret, note: "Store it now — it is shown only once." }); setHook({ url: "", events: [] })
          })}>Add endpoint</Button>
        </div>
        <div className="flex flex-wrap gap-2 mt-3 text-xs">{(p?.events ?? []).filter((e) => e !== "ping").map((e) => (
          <label key={e} className="flex items-center gap-1"><input type="checkbox" checked={hook.events.includes(e)} onChange={(x) => setHook({ ...hook, events: x.target.checked ? [...hook.events, e] : hook.events.filter((y) => y !== e) })} />{e}</label>))}
          <span className="text-ink-muted">(none ticked = all events)</span></div>
        {!!p?.endpoints.length && <div className="mt-4"><Table head={["URL", "Events", "Status", ""]}>
          {p.endpoints.map((e) => (
            <tr key={e.id}>
              <td className="font-mono text-xs break-all">{e.url}</td>
              <td className="text-xs">{e.events.length ? e.events.join(", ") : "all"}</td>
              <td><Badge value={e.active ? "active" : "disabled"} /></td>
              <td className="text-right whitespace-nowrap">{e.active && <>
                <Button variant="secondary" onClick={() => run(() => api(`/merchants/${id}/developer/webhooks/${e.id}/test`, { method: "POST" }), "Test event queued. Watch it below.")}>Send test</Button>{" "}
                <Button variant="ghost" onClick={() => run(() => api(`/merchants/${id}/webhooks/${e.id}`, { method: "DELETE" }), "Endpoint disabled.")}>Disable</Button></>}</td>
            </tr>))}
        </Table></div>}
      </Card>

      <Card className="mb-6">
        <div className="flex items-center justify-between mb-3">
          <h2 className="font-semibold">Webhook deliveries</h2>
          <Select value={dStatus} onChange={(e) => setDStatus(e.target.value)}><option value="">All</option><option value="pending">Retrying</option><option value="failed">Failed (gave up)</option><option value="succeeded">Delivered</option></Select>
        </div>
        {!deliveries.data?.length ? <Empty>No deliveries yet.</Empty> : (
          <Table head={["When", "Event", "Endpoint", "Status", "Tries", ""]}>
            {deliveries.data.map((d) => (
              <tr key={d.id}>
                <td className="text-xs whitespace-nowrap">{when(d.createdAt)}</td>
                <td><button className="text-left" onClick={() => setPayload(d)}><b>{d.type}</b><div className="font-mono text-xs text-ink-muted">{d.eventId}{d.replayOf ? " · replay" : ""}</div></button></td>
                <td className="font-mono text-xs break-all max-w-[220px]">{d.url}</td>
                <td><Badge value={d.status} />{d.lastError && <div className="text-xs text-red-600">{d.lastError}</div>}</td>
                <td>{d.attempts}</td>
                <td className="text-right">{d.status !== "pending" && <Button variant="ghost" onClick={() => run(() => api(`/merchants/${id}/developer/deliveries/${d.id}/replay`, { method: "POST" }), "Replay queued (same event id).")}>Replay</Button>}</td>
              </tr>))}
          </Table>
        )}
      </Card>

      <Card className="mb-6">
        <h2 className="font-semibold mb-2">Recent API requests</h2>
        {!p?.usage.recent.length ? <Empty>No API requests yet.</Empty> : (
          <Table head={["When", "Request", "Status", "Time", "Key"]}>
            {p.usage.recent.slice(0, 30).map((r, i) => (
              <tr key={i}><td className="text-xs whitespace-nowrap">{when(r.at)}</td><td className="font-mono text-xs">{r.method} {r.path}</td>
                <td><Badge value={String(r.status)} /></td><td className="text-xs">{r.ms} ms</td><td className="font-mono text-xs">{r.key}</td></tr>))}
          </Table>
        )}
      </Card>

      <Card>
        <h2 className="font-semibold mb-2">API reference</h2>
        <div className="text-sm grid gap-1 font-mono">
          {[["POST", "/checkout-links", "checkout:write"], ["GET", "/checkout-links/{id}", "checkout:read"], ["POST", "/subscription-sessions", "checkout:write"],
            ["GET", "/orders", "orders:read"], ["GET", "/orders/{id}", "orders:read"], ["POST", "/orders/{id}/fulfil", "orders:write"], ["POST", "/orders/{id}/refund", "refunds:write"],
            ["GET", "/subscriptions", "subscriptions:read"], ["GET", "/subscriptions/{id}", "subscriptions:read"], ["POST", "/subscriptions/{id}/cancel", "subscriptions:write"],
            ["GET", "/invoices", "subscriptions:read"], ["GET", "/transactions", "reports:read"]].map(([m, path, scope]) => (
            <p key={m + path} className="text-xs"><b>{m}</b> {p?.apiBaseUrl ?? ""}{path} <span className="text-ink-muted">· {scope}</span></p>))}
        </div>
        <p className="text-xs text-ink-muted mt-2">Send <code>Authorization: Bearer bkp_…</code>. 120 requests per minute per IP. A subscription session is a link where your customer reviews and authorises the plan in BukkaPay; you hear the result by webhook.</p>
      </Card>

      <Modal open={newKey.open} title="New API key" onClose={() => setNewKey({ ...newKey, open: false })}>
        <div className="grid gap-3">
          <Field label="Label"><Input value={newKey.label} onChange={(e) => setNewKey({ ...newKey, label: e.target.value })} placeholder="e.g. Production server" /></Field>
          <Field label="Mode" hint={p?.testKeysAvailable ? "Test keys work only on the BukkaPay sandbox." : "Test keys work only on the BukkaPay sandbox, not here."}>
            <Select value={newKey.mode} onChange={(e) => setNewKey({ ...newKey, mode: e.target.value })}><option value="live">Live</option>{p?.testKeysAvailable && <option value="test">Test</option>}</Select></Field>
          <div className="grid gap-1 text-sm">{(p?.scopes ?? []).map((s) => (
            <label key={s.scope} className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={newKey.scopes.includes(s.scope)}
              onChange={(e) => setNewKey({ ...newKey, scopes: e.target.checked ? [...newKey.scopes, s.scope] : newKey.scopes.filter((x) => x !== s.scope) })} />
              <span><b className="font-mono text-xs">{s.scope}</b> — {s.description}</span></label>))}</div>
          <Button disabled={!newKey.scopes.length} onClick={() => run(async () => {
            const r = await api<{ key: string; note: string }>(`/merchants/${id}/developer/keys`, { method: "POST", json: { label: newKey.label || undefined, scopes: newKey.scopes, mode: newKey.mode } })
            setNewKey({ ...newKey, open: false, label: "" }); setShown({ title: "Your new API key", value: r.key, note: r.note })
          })}>Create key</Button>
        </div>
      </Modal>
      <Modal open={!!shown} title={shown?.title ?? ""} onClose={() => setShown(null)}>
        <p className="text-sm text-ink-muted mb-2">{shown?.note}</p>
        <code className="block break-all rounded-lg bg-black/5 p-3 text-xs dark:bg-white/10">{shown?.value}</code>
        <div className="mt-3"><CopyButton text={shown?.value ?? ""} variant="primary" /></div>
      </Modal>
      <Modal open={!!payload} title={`${payload?.type ?? ""} · ${payload?.eventId ?? ""}`} onClose={() => setPayload(null)}>
        <pre className="max-h-[50vh] overflow-auto rounded-lg bg-black/5 p-3 text-xs dark:bg-white/10">{JSON.stringify({ id: payload?.eventId, type: payload?.type, data: payload?.payload }, null, 2)}</pre>
      </Modal>
    </>
  )
}
