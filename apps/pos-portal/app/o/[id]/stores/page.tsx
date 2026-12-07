"use client"

import { useParams } from "next/navigation"
import { useState } from "react"
import { Badge, Button, Card, Empty, Field, Input, Notice, PageHeader, Table } from "@/components/ui"
import { api } from "@/lib/api"
import { when } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Store = { id: string; code: string; name: string; city: string | null; status: string
  terminals: { id: string; code: string; label: string | null; status: string; lastSeenAt: string | null }[] }

/** Stores and tills, with the codes your POS sends as storeId / terminalId. */
export default function Stores() {
  const { id } = useParams<{ id: string }>()
  const { data, error, reload } = useData<{ stores: Store[] }>(`/merchants/${id}/pos`)
  const [store, setStore] = useState({ code: "", name: "", city: "" })
  const [till, setTill] = useState<Record<string, string>>({})
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  return (
    <>
      <PageHeader title="Stores & tills" subtitle="Every payment request names a store and till; BukkaPay checks both are registered and active." />
      {error && <Notice tone="error">{error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <Card>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Store code (storeId)"><Input value={store.code} onChange={(e) => setStore({ ...store, code: e.target.value })} /></Field>
          <Field label="Name"><Input value={store.name} onChange={(e) => setStore({ ...store, name: e.target.value })} /></Field>
          <Field label="City"><Input value={store.city} onChange={(e) => setStore({ ...store, city: e.target.value })} /></Field>
          <Button disabled={!store.code || !store.name} onClick={() => run(async () => {
            await api(`/merchants/${id}/pos/stores`, { method: "POST", json: store }); setStore({ code: "", name: "", city: "" })
          }, "Store added")}>Add store</Button>
        </div>
      </Card>
      {data?.stores.length ? data.stores.map((s) => (
        <Card key={s.id}>
          <div className="flex flex-wrap items-center gap-2"><p className="font-semibold">{s.name}</p><span className="font-mono text-xs">{s.code}</span><Badge value={s.status} /><span className="text-xs text-ink-muted">{s.city}</span></div>
          {s.terminals.length ? (
            <Table head={["Till (terminalId)", "Label", "Status", "Last request", ""]}>
              {s.terminals.map((t) => (
                <tr key={t.id} className="border-t">
                  <td className="p-2 font-mono text-xs">{t.code}</td><td className="p-2 text-xs">{t.label}</td><td className="p-2"><Badge value={t.status} /></td>
                  <td className="p-2 text-xs">{t.lastSeenAt ? when(t.lastSeenAt) : "never"}</td>
                  <td className="p-2"><Button variant="secondary" onClick={() => run(() => api(`/merchants/${id}/pos/terminals/${t.id}`, { method: "PATCH",
                    json: { status: t.status === "active" ? "suspended" : "active" } }), "Till updated")}>{t.status === "active" ? "Suspend" : "Activate"}</Button></td>
                </tr>))}
            </Table>) : <p className="mt-2 text-sm text-ink-muted">No tills yet.</p>}
          <div className="mt-3 flex items-end gap-2">
            <Field label="New till code"><Input value={till[s.id] ?? ""} onChange={(e) => setTill({ ...till, [s.id]: e.target.value })} /></Field>
            <Button variant="secondary" disabled={!till[s.id]} onClick={() => run(async () => {
              await api(`/merchants/${id}/pos/stores/${s.id}/terminals`, { method: "POST", json: { code: till[s.id] } }); setTill({ ...till, [s.id]: "" })
            }, "Till added")}>Add till</Button>
          </div>
        </Card>)) : <Card><Empty>No stores yet.</Empty></Card>}
    </>
  )
}
