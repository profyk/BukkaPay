"use client"

import { useParams } from "next/navigation"
import { useState } from "react"
import { CopyButton } from "@/components/copy-button"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Table } from "@/components/ui"
import { api } from "@/lib/api"
import { when } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Key = { id: string; prefix: string; label: string | null; mode: string; scopes: string[]; createdAt: string
  revokedAt: string | null; expiresAt: string | null; lastUsedAt: string | null }
type Portal = { keys: Key[]; scopes: { scope: string; description: string }[]; testKeysAvailable: boolean }

const POS_SCOPES = ["pos:read", "pos:write", "pos:refund"]

/** API keys: created here, shown once, stored only as a hash. Test keys exist only in the sandbox; production keys
 *  work for POS payments once BukkaPay has approved the integration. Rotation keeps the old secret for 24 hours. */
export default function Credentials() {
  const { id } = useParams<{ id: string }>()
  const { data, error, reload } = useData<Portal>(`/merchants/${id}/developer`)
  const [label, setLabel] = useState("POS server")
  const [scopes, setScopes] = useState<string[]>(POS_SCOPES)
  const [secret, setSecret] = useState<{ key: string; note: string } | null>(null)
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const mode = data?.testKeysAvailable ? "test" : "live"

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setMsg(null)
    try { await fn(); if (ok) setMsg({ tone: "success", text: ok }); reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const create = () => run(async () => {
    const r = await api<{ key: string; note: string }>(`/merchants/${id}/developer/keys`, { method: "POST", json: { label, scopes, mode } })
    setSecret({ key: r.key, note: r.note })
  })
  const rotate = (k: Key) => run(async () => {
    const r = await api<{ key: string; note: string }>(`/merchants/${id}/developer/keys/${k.id}/rotate`, { method: "POST" })
    setSecret({ key: r.key, note: r.note ?? "The old secret keeps working for 24 hours." })
  })
  const revoke = (k: Key) => run(() => api(`/merchants/${id}/api-keys/${k.id}`, { method: "DELETE" }), "Key revoked — it stops working immediately")

  return (
    <>
      <PageHeader title="Credentials" subtitle={data?.testKeysAvailable ? "Sandbox: test keys for building and simulating — no real money."
        : "Production: live keys. POS payments work once your integration is approved."} />
      {error && <Notice tone="error">{error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <Card>
        <p className="font-semibold">New {mode === "test" ? "sandbox (test)" : "production (live)"} key</p>
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <Field label="Label"><Input value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
          <fieldset className="text-sm"><legend className="mb-1 font-medium">Scopes</legend>
            <div className="flex flex-wrap gap-3">{(data?.scopes ?? []).filter((s) => s.scope.startsWith("pos:")).map((s) => (
              <label key={s.scope} className="flex items-center gap-1" title={s.description}>
                <input type="checkbox" checked={scopes.includes(s.scope)}
                  onChange={(e) => setScopes(e.target.checked ? [...scopes, s.scope] : scopes.filter((x) => x !== s.scope))} />
                <code>{s.scope}</code></label>))}</div>
          </fieldset>
          <Button disabled={!scopes.length} onClick={create}>Create key</Button>
        </div>
        <p className="mt-2 text-xs text-ink-muted">Keys belong on your POS server or middleware — never in a browser, a mobile app or the till's front-end.</p>
      </Card>
      <Card>
        {data?.keys.length ? (
          <Table head={["Key", "Mode", "Scopes", "Created", "Last used", "Status", ""]}>
            {data.keys.map((k) => (
              <tr key={k.id} className="border-t">
                <td className="p-2"><span className="font-mono text-xs">bkp_{k.prefix}_…</span><div className="text-xs text-ink-muted">{k.label}</div></td>
                <td className="p-2"><Badge value={k.mode} /></td>
                <td className="p-2 text-xs">{k.scopes.join(", ")}</td>
                <td className="p-2 text-xs">{when(k.createdAt)}</td>
                <td className="p-2 text-xs">{k.lastUsedAt ? when(k.lastUsedAt) : "never"}</td>
                <td className="p-2 text-xs">{k.revokedAt ? "revoked" : k.expiresAt ? `expires ${when(k.expiresAt)}` : "active"}</td>
                <td className="p-2">{!k.revokedAt && <div className="flex gap-1">
                  <Button variant="secondary" onClick={() => rotate(k)}>Rotate</Button>
                  <Button variant="danger" onClick={() => revoke(k)}>Revoke</Button></div>}</td>
              </tr>))}
          </Table>
        ) : <Empty>No keys yet.</Empty>}
      </Card>
      <Modal open={!!secret} title="Copy your key now" onClose={() => setSecret(null)}>
        {secret && <div className="space-y-3">
          <Notice tone="warn">{secret.note}</Notice>
          <p className="break-all rounded-xl bg-surface p-3 font-mono text-sm">{secret.key}</p>
          <CopyButton text={secret.key} />
        </div>}
      </Modal>
    </>
  )
}
