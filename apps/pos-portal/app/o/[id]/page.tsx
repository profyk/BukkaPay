"use client"

import Link from "next/link"
import { useParams } from "next/navigation"
import { useEffect, useState } from "react"
import { Badge, Button, Card, Field, Input, Notice, PageHeader, Stat } from "@/components/ui"
import { api, getEnv } from "@/lib/api"
import { useData } from "@/lib/hooks"

type Pos = { integration: { status: string; statusReason: string | null; allowedCurrencies: string[]; qrTtlSeconds: number } | null
  stores: { terminals: unknown[] }[]; webhookEvents: string[] }
type Portal = { keys: { revokedAt: string | null; mode: string; scopes: string[] }[]; endpoints: { active: boolean }[]
  usage: Record<string, any>; testKeysAvailable: boolean }

const STEPS = [
  ["Create a sandbox key", "Credentials → a test key with pos:read, pos:write and pos:refund."],
  ["Register a store and till", "Stores & tills, with the codes your POS already uses."],
  ["Add a webhook endpoint", "Webhooks → your HTTPS URL; send a test event and verify the signature."],
  ["Run the simulator", "Create a payment, show the QR, pay it with the sandbox BukkaPay app, see the webhook."],
  ["Request production access", "Apply for POS Connect: BukkaPay reviews the integration, then live keys work."],
]

export default function Overview() {
  const { id } = useParams<{ id: string }>()
  const pos = useData<Pos>(`/merchants/${id}/pos`)
  const portal = useData<Portal>(`/merchants/${id}/developer`)
  const [vendor, setVendor] = useState("")
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const [sandbox, setSandbox] = useState(false)
  useEffect(() => setSandbox(getEnv() === "sandbox"), [])
  const integ = pos.data?.integration
  const liveKeys = portal.data?.keys.filter((k) => !k.revokedAt && k.scopes.some((s) => s.startsWith("pos:"))) ?? []
  const apply = async () => {
    try {
      await api(`/merchants/${id}/pos/apply`, { method: "POST", json: { posVendor: vendor || null, currencies: [] } })
      setMsg({ tone: "success", text: sandbox ? "POS Connect is active in the sandbox."
        : "Production access requested — BukkaPay reviews the integration before live payments." })
      pos.reload()
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  return (
    <>
      <PageHeader title="Overview" subtitle="BukkaPay POS Connect: your POS creates a payment, shows a one-time QR, the customer pays in the BukkaPay app." />
      {(pos.error || portal.error) && <Notice tone="error">{pos.error || portal.error}</Notice>}
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      <div className="grid gap-3 sm:grid-cols-4">
        <Stat label="Integration" value={integ ? <Badge value={integ.status} /> : "not requested"} />
        <Stat label="POS keys" value={liveKeys.length} />
        <Stat label="Webhook endpoints" value={portal.data?.endpoints.filter((e) => e.active).length ?? 0} />
        <Stat label="Tills" value={pos.data?.stores.reduce((n, s) => n + s.terminals.length, 0) ?? 0} />
      </div>
      <Card>
        <p className="font-semibold">{sandbox ? "POS Connect (sandbox)" : "Production access"}</p>
        {integ ? (
          <p className="mt-1 text-sm text-ink-muted">Status: <Badge value={integ.status} /> {integ.statusReason ? `— ${integ.statusReason}` : ""}
            {integ.status === "active" && ` · currencies ${integ.allowedCurrencies.join(", ")} · QR valid ${integ.qrTtlSeconds}s`}</p>
        ) : null}
        {(!integ || integ.status === "rejected") && (
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <Field label="Your POS system"><Input value={vendor} onChange={(e) => setVendor(e.target.value)} placeholder="vendor / product" /></Field>
            <Button onClick={apply}>{sandbox ? "Activate POS Connect" : "Request production access"}</Button>
          </div>)}
        <p className="mt-2 text-xs text-ink-muted">{sandbox
          ? "Sandbox: verify the test business on the Organisations page first; POS Connect is then activated at once. Test money only."
          : "Production requires the business to be verified (KYB). Until approval, live keys are refused for POS payments; build against the sandbox."}</p>
      </Card>
      <Card>
        <p className="font-semibold mb-3">Get to your first payment</p>
        <ol className="grid gap-3 sm:grid-cols-2">
          {STEPS.map(([t, d], i) => <li key={t} className="text-sm"><span className="font-semibold">{i + 1}. {t}</span><br /><span className="text-ink-muted">{d}</span></li>)}
        </ol>
        <p className="mt-3 text-sm"><Link className="underline" href="/docs">Read the API documentation</Link></p>
      </Card>
    </>
  )
}
