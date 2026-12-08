"use client"

import Link from "next/link"
import { useEffect, useState } from "react"
import { TopBar } from "@/components/portal-shell"
import { Badge, Button, Card, Empty, Field, Input, Notice, PageHeader, Select } from "@/components/ui"
import { type Env, api, getEnv } from "@/lib/api"
import { useData, type Membership } from "@/lib/hooks"

const DEV_ROLES = ["owner", "admin", "manager"]
const TYPES: [string, string][] = [
  ["retail", "Shop / retail"], ["restaurant", "Restaurant, café or takeaway"], ["online", "Online store"],
  ["services", "Services"], ["sme", "Other small business"], ["other", "Something else"],
]

/** The organisations (BukkaPay businesses) this account belongs to. Integration access follows the business role.
 *  In the sandbox, a developer can create a test business and verify it at once. */
export default function OrgsPage() {
  const { data, error, loading, reload } = useData<Membership[]>("/merchant-memberships")
  const [env, setE] = useState<Env>("production")
  const [name, setName] = useState("")
  const [type, setType] = useState("retail")
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  useEffect(() => setE(getEnv()), [])
  const sandbox = env === "sandbox"

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const create = () => run(async () => {
    await api("/merchants", { method: "POST", json: { businessName: name.trim(), businessType: type } })
    setName("")
  }, "Test business created — verify it to use POS Connect")

  return (
    <div className="min-h-screen">
      <TopBar />
      <div className="mx-auto max-w-4xl space-y-6 px-4 py-8">
        <PageHeader title="Your organisations" subtitle="Each BukkaPay business is an organisation with its own credentials, webhooks and POS data." />
        {error && <Notice tone="error">{error}</Notice>}
        {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
        {sandbox && (
          <Card>
            <p className="font-semibold">Create a test business</p>
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Field label="Business name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Test Supermarket" /></Field>
              <Field label="Type"><Select value={type} onChange={(e) => setType(e.target.value)}>
                {TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
              <Button disabled={!name.trim()} onClick={create}>Create</Button>
            </div>
            <p className="mt-2 text-xs text-ink-muted">Sandbox only: no documents needed — verify it below with one click.</p>
          </Card>
        )}
        {loading ? <p className="text-sm text-ink-muted">Loading…</p> : data?.length ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {data.map((m) => {
              const can = DEV_ROLES.includes(m.role)
              const verify = sandbox && m.role === "owner" && m.kybStatus !== "approved"
              const inner = (
                <Card className={can ? "hover:border-brand-300" : "opacity-60"}>
                  <p className="font-semibold">{m.businessName}</p>
                  <p className="mt-1 text-sm text-ink-muted">Your role: {m.role} · {m.country} · {m.currency}</p>
                  <div className="mt-2 flex gap-2"><Badge value={`KYB ${m.kybStatus}`} />{!m.isActive && <Badge value="inactive" />}</div>
                  {!can && <p className="mt-2 text-xs text-ink-muted">Integration access needs the owner, admin or manager role.</p>}
                </Card>)
              return (
                <div key={m.id} className="space-y-2">
                  {can ? <Link href={`/o/${m.id}`}>{inner}</Link> : inner}
                  {verify && <Button variant="secondary" onClick={() => run(() => api(`/sandbox/merchants/${m.id}/verify`, { method: "POST" }),
                    `${m.businessName} is verified (sandbox)`)}>Verify instantly (sandbox)</Button>}
                </div>)
            })}
          </div>
        ) : <Empty>{sandbox ? "No test businesses yet — create one above."
          : "No organisations on this account. Create and verify a business in the merchant dashboard, or ask a business owner to invite you."}</Empty>}
      </div>
    </div>
  )
}
