"use client"

import { useEffect, useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { can, useData } from "@/lib/hooks"
import { money, when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Notice, PageHeader, Select, Stat, Table, PasswordInput } from "@/components/ui"
import { useMerchant } from "@/components/merchant-context"

type Agent = {
  id: string; name: string; address: string; city?: string; country: string; currency: string; phone?: string
  openingHours?: string; latitude?: string; longitude?: string; status: string; dailyLimit: string; approvedAt?: string
  agentType?: string; agentTypeLabel?: string
}
type Earn = { count: number; earned: string; volume: string }
type AgentInfo = {
  agent: Agent | null; eligible?: boolean; kybStatus?: string; verificationTier?: string; float?: string; todayVolume?: string
  earnings?: { today: Record<"cash_in" | "cash_out", Earn>; last30Days: Record<"cash_in" | "cash_out", Earn>; todayTotal: string; monthTotal: string }
}
const AGENT_TYPES: [string, string][] = [
  ["sme", "Registered SME"], ["business", "Registered business / retail chain"], ["supermarket", "Supermarket"],
  ["money_market", "Money market / money-transfer counter"],
]
type Tx = {
  id: string; reference: string; kind: string; status: string; currency: string; amount: string; fee: string
  commission: string; createdAt: string; completedAt?: string; customerName?: string
}

export default function AgentPage() {
  const { id } = useParams<{ id: string }>()
  const merchant = useMerchant()
  const info = useData<AgentInfo>(`/merchants/${id}/agent`)
  const agent = info.data?.agent
  const txs = useData<Tx[]>(agent ? `/merchants/${id}/agent/transactions` : null)
  const reloadAll = () => { info.reload(); txs.reload() }
  const [editing, setEditing] = useState(false)

  return (
    <>
      <PageHeader
        title="Cash agent"
        subtitle="Earn on every customer you serve. Each cash-in and cash-out carries a small fee (R10 in South Africa) that you share 50/50 with BukkaPay. Cash-in: take the customer's cash plus the fee and send the money to their wallet from your float. Cash-out: enter their one-time code and hand over the cash. Open to registered businesses: SMEs, supermarkets, retail chains and money markets."
      />
      {info.error && <Notice tone="error">{info.error}</Notice>}
      {info.data && !agent && (
        info.data.eligible
          ? (can(merchant?.role, "settings") ? <ApplyForm id={id} onDone={reloadAll} /> : <Notice tone="info">Ask the business owner or an admin to apply.</Notice>)
          : <Notice tone="warn">{info.data.verificationTier === "individual"
              ? "Cash agents must be registered businesses (SMEs, businesses, supermarkets, money markets). Upgrade your verification with your company registration to apply."
              : "Complete business verification (with your company registration) first. You can apply while it's being reviewed."}</Notice>
      )}
      {agent && (
        <div className="space-y-6">
          {agent.status === "pending" && <Notice tone="info">Your application is with BukkaPay for review. You can start serving customers once it's approved.</Notice>}
          {agent.status === "suspended" && <Notice tone="error">Your cash agent account is suspended. Contact BukkaPay support.</Notice>}
          <div className="grid sm:grid-cols-4 gap-4">
            <Stat label="Status" value={<Badge value={agent.status} />} />
            <Stat label="Float (your balance)" value={money(info.data?.float, agent.currency)} sub="Cash-ins are paid from this" />
            <Stat label="Last 24 hours" value={money(info.data?.todayVolume, agent.currency)} sub={`Limit ${money(agent.dailyLimit, agent.currency)}`} />
            <Stat label="Location" value={<span className="text-base">{agent.city ?? "—"}</span>} sub={`${agent.agentTypeLabel ?? ""} · ${agent.address}`} />
          </div>
          {info.data?.earnings && (
            <div className="grid sm:grid-cols-3 gap-4">
              <Stat label="Earned today" value={money(info.data.earnings.todayTotal, agent.currency)}
                    sub={`${info.data.earnings.today.cash_in.count} cash-ins · ${info.data.earnings.today.cash_out.count} cash-outs`} />
              <Stat label="Earned last 30 days" value={money(info.data.earnings.monthTotal, agent.currency)}
                    sub={`${info.data.earnings.last30Days.cash_in.count + info.data.earnings.last30Days.cash_out.count} customers served`} />
              <Stat label="Cash handled (30 days)"
                    value={money(String(Number(info.data.earnings.last30Days.cash_in.volume) + Number(info.data.earnings.last30Days.cash_out.volume)), agent.currency)}
                    sub="Deposits + withdrawals" />
            </div>
          )}
          {can(merchant?.role, "finance") && <FloatTopUp id={id} currency={agent.currency} onDone={reloadAll} />}
          {agent.status === "active" && can(merchant?.role, "collect") && (
            <div className="grid lg:grid-cols-2 gap-6">
              <CashIn id={id} currency={agent.currency} onDone={reloadAll} />
              <CashOut id={id} onDone={reloadAll} />
            </div>
          )}
          <Card>
            <div className="flex items-center justify-between mb-3">
              <p className="font-semibold">Transactions</p>
              {can(merchant?.role, "settings") && <Button variant="secondary" onClick={() => setEditing(!editing)}>{editing ? "Close" : "Edit details"}</Button>}
            </div>
            {editing && <div className="mb-6"><ApplyForm id={id} agent={agent} onDone={() => { setEditing(false); reloadAll() }} /></div>}
            {txs.error && <Notice tone="error">{txs.error}</Notice>}
            {!txs.data?.length ? <Empty>No cash transactions yet.</Empty> : (
              <Table head={["Reference", "Type", "Amount", "You earned", "Status", "When"]}>
                {txs.data.map((t) => (
                  <tr key={t.id}>
                    <td className="font-mono text-xs">{t.reference}</td>
                    <td>{t.kind === "cash_in" ? "Cash in" : "Cash out"}</td>
                    <td className="tabular-nums">{money(t.amount, t.currency)}</td>
                    <td className="tabular-nums">{money(t.commission, t.currency)}</td>
                    <td><Badge value={t.status} /></td>
                    <td>{when(t.completedAt ?? t.createdAt)}</td>
                  </tr>
                ))}
              </Table>
            )}
          </Card>
        </div>
      )}
    </>
  )
}

function ApplyForm({ id, agent, onDone }: { id: string; agent?: Agent; onDone: () => void }) {
  const [f, setF] = useState({
    displayName: agent?.name ?? "", address: agent?.address ?? "", city: agent?.city ?? "", phone: agent?.phone ?? "",
    openingHours: agent?.openingHours ?? "", latitude: agent?.latitude ?? "", longitude: agent?.longitude ?? "",
    agentType: agent?.agentType ?? "sme",
  })
  const [msg, setMsg] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (k: keyof typeof f, v: string) => setF((x) => ({ ...x, [k]: v }))
  const submit = async () => {
    setBusy(true); setMsg(null)
    try {
      await api(`/merchants/${id}/agent`, { method: "POST", json: {
        displayName: f.displayName, address: f.address, city: f.city || null, phone: f.phone || null,
        openingHours: f.openingHours || null, agentType: f.agentType,
        latitude: f.latitude ? Number(f.latitude) : null, longitude: f.longitude ? Number(f.longitude) : null,
      } })
      onDone()
    } catch (e: any) { setMsg(e.message) } finally { setBusy(false) }
  }
  const useMyLocation = () => {
    if (!navigator.geolocation) { setMsg("This browser can't share your location. Enter the coordinates instead."); return }
    navigator.geolocation.getCurrentPosition((p) => {
      set("latitude", p.coords.latitude.toFixed(6)); set("longitude", p.coords.longitude.toFixed(6))
    }, (err) => setMsg(`Couldn't get your location (${err.message}). Allow location access or enter the coordinates.`))
  }
  return (
    <Card>
      <p className="font-semibold mb-3">{agent ? "Agent details" : "Become a BukkaPay cash agent"}</p>
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Name customers will see"><Input value={f.displayName} onChange={(e) => set("displayName", e.target.value)} /></Field>
        <Field label="Type of business">
          <Select value={f.agentType} onChange={(e) => set("agentType", e.target.value)}>
            {AGENT_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </Select>
        </Field>
        <Field label="Phone"><Input value={f.phone} onChange={(e) => set("phone", e.target.value)} /></Field>
        <Field label="Street address"><Input value={f.address} onChange={(e) => set("address", e.target.value)} /></Field>
        <Field label="Town / city"><Input value={f.city} onChange={(e) => set("city", e.target.value)} /></Field>
        <Field label="Opening hours" hint="e.g. Mon–Sat 08:00–18:00"><Input value={f.openingHours} onChange={(e) => set("openingHours", e.target.value)} /></Field>
        <Field label="Map location (optional)" hint="Helps customers find you">
          <div className="flex gap-2">
            <Input placeholder="Latitude" value={f.latitude} onChange={(e) => set("latitude", e.target.value)} />
            <Input placeholder="Longitude" value={f.longitude} onChange={(e) => set("longitude", e.target.value)} />
            <Button variant="secondary" type="button" onClick={useMyLocation}>Here</Button>
          </div>
        </Field>
      </div>
      <Button className="mt-4" disabled={busy || f.displayName.length < 2 || f.address.length < 5} onClick={submit}>
        {agent ? "Save details" : "Apply"}
      </Button>
      {msg && <div className="mt-3"><Notice tone="error">{msg}</Notice></div>}
    </Card>
  )
}

function CashIn({ id, currency, onDone }: { id: string; currency: string; onDone: () => void }) {
  const [customer, setCustomer] = useState("")
  const [amount, setAmount] = useState("")
  const [pin, setPin] = useState("")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)
  const [confirming, setConfirming] = useState(false)
  const [quote, setQuote] = useState<{ fee: string; customerPays: string; agentEarns: string; floatNeeded: string } | null>(null)
  useEffect(() => {
    setQuote(null)
    if (!(Number(amount) > 0)) return
    const t = setTimeout(() => {
      api<any>(`/merchants/${id}/agent/cash-in/quote?amount=${encodeURIComponent(amount)}`).then(setQuote).catch(() => setQuote(null))
    }, 350)
    return () => clearTimeout(t)
  }, [amount, id])
  const submit = async () => {
    setBusy(true); setMsg(null)
    try {
      const tx = await api<Tx>(`/merchants/${id}/agent/cash-in`, { method: "POST", json: { customer: customer.trim(), amount, pin } })
      setMsg({ tone: "success", text: `Done. ${money(tx.amount, tx.currency)} is in ${tx.customerName ?? "the customer"}'s wallet. Ref ${tx.reference}. You earned ${money(tx.commission, tx.currency)}.` })
      setCustomer(""); setAmount(""); setPin(""); setConfirming(false); onDone()
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) } finally { setBusy(false) }
  }
  return (
    <Card>
      <p className="font-semibold">Cash in (deposit)</p>
      <p className="text-sm text-ink-muted mb-3">Take the customer's cash (amount + fee) first, then send the amount to their wallet.</p>
      <div className="space-y-3">
        <Field label="Customer's wallet ID or username"><Input value={customer} onChange={(e) => { setCustomer(e.target.value); setConfirming(false) }} /></Field>
        <Field label={`Amount (${currency})`}><Input inputMode="decimal" value={amount} onChange={(e) => { setAmount(e.target.value); setConfirming(false) }} /></Field>
        {quote && Number(amount) > 0 && (
          <div className="rounded-xl bg-brand-50 dark:bg-white/5 p-3 text-sm space-y-1">
            <p><b>Take {money(quote.customerPays, currency)} cash</b> from the customer ({money(amount, currency)} + {money(quote.fee, currency)} fee)</p>
            <p>They get {money(amount, currency)} in their wallet · <b>you earn {money(quote.agentEarns, currency)}</b></p>
            <p className="text-xs text-ink-muted">Uses {money(quote.floatNeeded, currency)} of your float (the amount + BukkaPay's half of the fee).</p>
          </div>
        )}
        {confirming && <Field label="Your PIN"><PasswordInput inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>}
      </div>
      {!confirming
        ? <Button className="mt-4" disabled={!customer || !amount} onClick={() => setConfirming(true)}>Continue</Button>
        : <div className="mt-4 flex gap-2">
            <Button disabled={busy || !pin} onClick={submit}>Send {money(amount, currency)}</Button>
            <Button variant="ghost" onClick={() => setConfirming(false)}>Back</Button>
          </div>}
      {msg && <div className="mt-3"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
    </Card>
  )
}

function CashOut({ id, onDone }: { id: string; onDone: () => void }) {
  const [code, setCode] = useState("")
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<Tx | null>(null)
  const [msg, setMsg] = useState<string | null>(null)
  const submit = async () => {
    setBusy(true); setMsg(null); setDone(null)
    try {
      const tx = await api<Tx>(`/merchants/${id}/agent/cash-out`, { method: "POST", json: { code: code.replace(/\D/g, "") } })
      setDone(tx); setCode(""); onDone()
    } catch (e: any) { setMsg(e.message) } finally { setBusy(false) }
  }
  return (
    <Card>
      <p className="font-semibold">Cash out (withdrawal)</p>
      <p className="text-sm text-ink-muted mb-3">The customer creates an 8-digit code in their app. Enter it, then hand over the amount shown.</p>
      <Field label="Customer's code">
        <Input inputMode="numeric" maxLength={9} placeholder="1234 5678" className="tracking-[0.3em] text-lg font-mono"
               value={code} onChange={(e) => setCode(e.target.value)} />
      </Field>
      <Button className="mt-4" disabled={busy || code.replace(/\D/g, "").length !== 8} onClick={submit}>Check code and pay out</Button>
      {done && (
        <div className="mt-4 rounded-2xl bg-emerald-50 border border-emerald-200 p-4 text-center">
          <p className="text-sm text-emerald-800">Hand over</p>
          <p className="text-3xl font-display font-semibold text-emerald-900">{money(done.amount, done.currency)}</p>
          <p className="text-xs text-emerald-800 mt-1">Ref {done.reference} · you earned {money(done.commission, done.currency)}</p>
        </div>
      )}
      {msg && <div className="mt-3"><Notice tone="error">{msg}</Notice></div>}
    </Card>
  )
}


function FloatTopUp({ id, currency, onDone }: { id: string; currency: string; onDone: () => void }) {
  const [amount, setAmount] = useState("")
  const [busy, setBusy] = useState(false)
  const [pending, setPending] = useState<{ reference: string; redirectUrl?: string | null; bankInfo?: Record<string, string> | null } | null>(null)
  const [msg, setMsg] = useState<{ tone: "error" | "success" | "info"; text: string } | null>(null)
  const start = async () => {
    setBusy(true); setMsg(null)
    try {
      const r = await api<any>(`/merchants/${id}/float/topup`, { method: "POST", json: { amount } })
      setPending(r)
      if (r.redirectUrl) window.open(r.redirectUrl, "_blank", "noopener")
      setMsg({ tone: "info", text: `Deposit ${r.reference} started. Your float updates as soon as the bank confirms.` })
      onDone()
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) } finally { setBusy(false) }
  }
  return (
    <Card>
      <p className="font-semibold">Top up your float</p>
      <p className="text-sm text-ink-muted mb-3">Cash-ins are paid from your float. Add money by bank deposit (Instant EFT); cash-outs also add to it.</p>
      <div className="flex flex-wrap gap-2 items-end">
        <Field label={`Amount (${currency})`}><Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^0-9.]/g, ""))} placeholder="1000" /></Field>
        <Button disabled={busy || !(Number(amount) >= 50)} onClick={start}>{busy ? "Starting…" : "Deposit by bank"}</Button>
      </div>
      {pending?.bankInfo && !pending.redirectUrl && (
        <div className="mt-3 text-sm">{Object.entries(pending.bankInfo).map(([k, v]) => <p key={k}><span className="text-ink-muted">{k}:</span> {String(v)}</p>)}</div>
      )}
      {msg && <div className="mt-3"><Notice tone={msg.tone as any}>{msg.text}</Notice></div>}
    </Card>
  )
}
