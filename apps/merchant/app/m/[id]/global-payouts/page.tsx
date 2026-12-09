"use client"

import { useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { money, when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Select, Stat, Table } from "@/components/ui"

type Overview = {
  feature: { status: string; message: string | null }; kybStatus: string; role: string; canApprove: boolean
  balances: { currency: string; balance: string }[]
  corridors: { country: string; currency: string; mobileWallet: boolean; operators: string[] }[]
  reviewThresholds: Record<string, string>
}
type Beneficiary = { id: string; nickname: string | null; name: string; country: string; currency: string; method: string; bankName: string | null; operator: string | null; account: string | null }
type Payout = {
  id: string; reference: string; status: string; statusLabel: string; sendCurrency: string; sendAmount: string; fee: string; total: string
  receiveCurrency: string; receiveAmount: string; rate: string | null; providerReference: string | null; failureReason: string | null
  quoteExpiresAt: string; createdAt: string; completedAt: string | null; reviewNote: string | null
  beneficiary: { name: string; country: string; currency: string; method: string } | null
}
const PURPOSES = [["supplier_payment", "Supplier payment"], ["salary", "Salary"], ["services", "Services"], ["refund", "Refund"], ["other", "Other"]]

export default function GlobalPayouts() {
  const { id } = useParams<{ id: string }>()
  const { data: ov, error: ovError } = useData<Overview>(`/merchants/${id}/global-payouts/overview`)
  const { data: bens, reload: reloadBens } = useData<Beneficiary[]>(`/merchants/${id}/global-payouts/beneficiaries`)
  const [status, setStatus] = useState("")
  const { data: list, reload } = useData<{ items: Payout[]; pages: number }>(`/merchants/${id}/global-payouts${status ? `?status=${status}` : ""}`)
  const [msg, setMsg] = useState<{ tone: "error" | "success" | "warn"; text: string } | null>(null)
  const [adding, setAdding] = useState(false)
  const [b, setB] = useState<Record<string, string>>({ method: "bank" })
  const [form, setForm] = useState({ beneficiaryId: "", sourceCurrency: "", amount: "", purpose: "supplier_payment" })
  const [quote, setQuote] = useState<Payout | null>(null)
  const [pin, setPin] = useState("")
  const [dupeAsked, setDupeAsked] = useState(false)  // the API warned about a possible duplicate
  const [dupeOk, setDupeOk] = useState(false)  // the user ticked "it's not a duplicate"
  const [acting, setActing] = useState<{ p: Payout; kind: "approve" | "reject" } | null>(null)
  const [reason, setReason] = useState("")

  const live = ov?.feature.status === "available"
  const corridor = ov?.corridors.find((c) => c.country === b.country)
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload() } catch (e: any) {
      if (e.status === 409 && /duplicate/i.test(e.message)) { setDupeAsked(true); setMsg({ tone: "warn", text: e.message }) }
      else setMsg({ tone: "error", text: e.message })
    }
  }
  const exportCsv = () => {
    const rows = [["reference", "status", "beneficiary", "country", "sent", "fee", "total", "currency", "received", "receive_currency", "provider_reference", "created", "completed"],
      ...(list?.items ?? []).map((p) => [p.reference, p.statusLabel, p.beneficiary?.name ?? "", p.beneficiary?.country ?? "", p.sendAmount, p.fee, p.total, p.sendCurrency, p.receiveAmount, p.receiveCurrency, p.providerReference ?? "", p.createdAt, p.completedAt ?? ""])]
    const a = document.createElement("a")
    a.href = URL.createObjectURL(new Blob([rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n")], { type: "text/csv" }))
    a.download = "global-payouts.csv"
    a.click()
  }

  return (
    <>
      <PageHeader title="Global payouts" subtitle="Pay suppliers and partners from your business balance, in their currency, to approved beneficiaries. Payouts requested by staff need the owner's approval; large payouts are also reviewed by BukkaPay. A payout shows Completed only when the payout partner confirms delivery."
        actions={<Button variant="secondary" disabled={!list?.items.length} onClick={exportCsv}>Download report</Button>} />
      {ovError && <Notice tone="error">{ovError}</Notice>}
      {ov && !live && <div className="mb-4"><Notice tone="warn">Global payouts aren't open for your business yet: {ov.feature.message}</Notice></div>}
      {ov && ov.kybStatus !== "approved" && <div className="mb-4"><Notice tone="warn">Business verification must be approved before you can pay out.</Notice></div>}
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}

      {ov && <div className="grid gap-4 sm:grid-cols-3 mb-6">
        {ov.balances.length ? ov.balances.map((x) => <Stat key={x.currency} label={`Balance ${x.currency}`} value={money(x.balance, x.currency)} />) : <Stat label="Balance" value="—" />}
        <Stat label="BukkaPay review above" value={Object.entries(ov.reviewThresholds).map(([c, v]) => money(v, c)).join(" · ")} />
      </div>}

      {live && <Card className="mb-6">
        <h2 className="font-semibold mb-3">New payout</h2>
        <div className="grid sm:grid-cols-4 gap-3 items-end">
          <Field label="Beneficiary"><Select value={form.beneficiaryId} onChange={(e) => setForm({ ...form, beneficiaryId: e.target.value })}>
            <option value="">Choose…</option>{(bens ?? []).map((x) => <option key={x.id} value={x.id}>{x.nickname || x.name} · {x.country} · {x.currency}</option>)}</Select></Field>
          <Field label="Pay from"><Select value={form.sourceCurrency} onChange={(e) => setForm({ ...form, sourceCurrency: e.target.value })}>
            <option value="">Balance…</option>{(ov?.balances ?? []).map((x) => <option key={x.currency} value={x.currency}>{x.currency} ({money(x.balance, x.currency)})</option>)}</Select></Field>
          <Field label={`Amount${form.sourceCurrency ? ` (${form.sourceCurrency})` : ""}`}><Input inputMode="decimal" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} /></Field>
          <Field label="Purpose"><Select value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })}>{PURPOSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
        </div>
        <div className="flex gap-2 mt-4">
          <Button disabled={!form.beneficiaryId || !form.sourceCurrency || !form.amount} onClick={() => run(async () => {
            setQuote(await api<Payout>(`/merchants/${id}/global-payouts/quote`, { method: "POST", json: form })); setPin(""); setDupeAsked(false); setDupeOk(false)
          }, "Quote ready. Check it and confirm with your PIN.")}>Get quote</Button>
          <Button variant="secondary" onClick={() => setAdding(true)}>Add beneficiary</Button>
        </div>
      </Card>}

      {!!bens?.length && (
        <Card className="mb-6">
          <p className="font-semibold mb-3">Saved beneficiaries</p>
          <Table head={["Name", "Country", "Paid by", "Account", ""]}>
            {bens.map((x) => (
              <tr key={x.id} className="border-t border-line dark:border-white/10">
                <td className="px-4 py-3">{x.nickname || x.name}{x.nickname && <div className="text-xs text-ink-muted">{x.name}</div>}</td>
                <td className="px-4 py-3">{x.country} · {x.currency}</td>
                <td className="px-4 py-3 capitalize">{x.method === "bank" ? x.bankName ?? "Bank" : x.operator ?? "Mobile wallet"}</td>
                <td className="px-4 py-3 font-mono text-xs">{x.account ?? "—"}</td>
                <td className="px-4 py-3 text-right">
                  <Button variant="ghost" onClick={() => {
                    if (!window.confirm(`Remove ${x.nickname || x.name}? Past payouts keep their details.`)) return
                    void run(async () => { await api(`/merchants/${id}/global-payouts/beneficiaries/${x.id}`, { method: "DELETE" }); reloadBens() },
                      "Beneficiary removed.")
                  }}>Remove</Button>
                </td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      <Modal open={!!quote} title={`Confirm payout ${quote?.reference ?? ""}`} onClose={() => setQuote(null)}>
        {quote && <div className="grid gap-2 text-sm">
          <p>To <b>{quote.beneficiary?.name}</b> ({quote.beneficiary?.country}, {quote.beneficiary?.method})</p>
          <p>You send {money(quote.sendAmount, quote.sendCurrency)} + fee {money(quote.fee, quote.sendCurrency)} = <b>{money(quote.total, quote.sendCurrency)}</b></p>
          <p>They receive <b>{money(quote.receiveAmount, quote.receiveCurrency)}</b>{quote.rate ? ` · rate ${Number(quote.rate).toFixed(4)}` : ""}</p>
          <p className="text-ink-muted">Quote valid until {when(quote.quoteExpiresAt)}. {ov?.canApprove ? "" : "Your business owner must approve it."}</p>
          <Field label="Your PIN"><Input type="password" inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
          {dupeAsked && <label className="flex items-center gap-2"><input type="checkbox" checked={dupeOk} onChange={(e) => setDupeOk(e.target.checked)} />It's not a duplicate — send it</label>}
          <Button disabled={pin.length < 4} onClick={() => run(async () => {
            const p = await api<Payout>(`/merchants/${id}/global-payouts/${quote.id}/submit`, { method: "POST", json: { pin, confirmDuplicate: dupeOk } })
            setQuote(null); setForm({ ...form, amount: "" })
            setMsg({ tone: "success", text: `${p.reference}: ${p.statusLabel}` })
          }, "Payout sent on.")}>{ov?.canApprove ? "Send payout" : "Request approval"}</Button>
        </div>}
      </Modal>

      <Modal open={adding} title="Add beneficiary" onClose={() => setAdding(false)}>
        <div className="grid gap-3">
          <Field label="Country"><Select value={b.country ?? ""} onChange={(e) => { const c = ov?.corridors.find((x) => x.country === e.target.value); setB({ ...b, country: e.target.value, currency: c?.currency ?? "" }) }}>
            <option value="">Choose…</option>{(ov?.corridors ?? []).map((c) => <option key={c.country} value={c.country}>{c.country} · {c.currency}</option>)}</Select></Field>
          <Field label="Paid to"><Select value={b.method} onChange={(e) => setB({ ...b, method: e.target.value })}><option value="bank">Bank account</option>{corridor?.mobileWallet && <option value="mobile_wallet">Mobile wallet</option>}</Select></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="First name"><Input value={b.firstName ?? ""} onChange={(e) => setB({ ...b, firstName: e.target.value })} /></Field>
            <Field label="Last name / company"><Input value={b.lastName ?? ""} onChange={(e) => setB({ ...b, lastName: e.target.value })} /></Field>
          </div>
          {b.method === "bank" ? <>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Bank code"><Input value={b.bankCode ?? ""} onChange={(e) => setB({ ...b, bankCode: e.target.value })} /></Field>
              <Field label="Bank name"><Input value={b.bankName ?? ""} onChange={(e) => setB({ ...b, bankName: e.target.value })} /></Field>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Account number"><Input value={b.accountNumber ?? ""} onChange={(e) => setB({ ...b, accountNumber: e.target.value })} /></Field>
              <Field label="Branch code"><Input value={b.branchCode ?? ""} onChange={(e) => setB({ ...b, branchCode: e.target.value })} /></Field>
            </div>
          </> : <div className="grid grid-cols-2 gap-3">
            <Field label="Mobile number"><Input value={b.msisdn ?? ""} onChange={(e) => setB({ ...b, msisdn: e.target.value })} /></Field>
            <Field label="Operator"><Select value={b.operator ?? ""} onChange={(e) => setB({ ...b, operator: e.target.value })}><option value="">Choose…</option>{(corridor?.operators ?? []).map((o) => <option key={o}>{o}</option>)}</Select></Field>
          </div>}
          <Field label="Nickname (optional)"><Input value={b.nickname ?? ""} onChange={(e) => setB({ ...b, nickname: e.target.value })} /></Field>
          <Button disabled={!b.country || !b.firstName || !b.lastName} onClick={() => run(async () => {
            await api(`/merchants/${id}/global-payouts/beneficiaries`, { method: "POST", json: b }); setAdding(false); setB({ method: "bank" }); reloadBens()
          }, "Beneficiary saved. They're screened before every payout.")}>Save beneficiary</Button>
        </div>
      </Modal>

      <div className="flex gap-3 items-end mb-4">
        <Field label="Status"><Select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>{[["pending_approval", "Pending approval"], ["under_review", "Under review"], ["submitted", "Submitted to provider"], ["paid", "Completed"], ["reversed", "Reversed"], ["rejected", "Rejected"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
      </div>
      {!list?.items.length ? <Empty>No payouts yet.</Empty> : (
        <Table head={["Created", "Reference", "Beneficiary", "Sent", "They receive", "Status", ""]}>
          {list.items.map((p) => (
            <tr key={p.id}>
              <td className="whitespace-nowrap">{when(p.createdAt)}</td>
              <td className="font-mono text-xs">{p.reference}{p.providerReference && <div className="text-ink-muted">{p.providerReference}</div>}</td>
              <td>{p.beneficiary?.name}<div className="text-xs text-ink-muted">{p.beneficiary?.country} · {p.beneficiary?.method}</div></td>
              <td>{money(p.total, p.sendCurrency)}<div className="text-xs text-ink-muted">fee {money(p.fee, p.sendCurrency)}</div></td>
              <td>{money(p.receiveAmount, p.receiveCurrency)}</td>
              <td><Badge value={p.statusLabel} />{(p.failureReason || p.reviewNote) && <div className="text-xs text-ink-muted max-w-[220px]">{p.failureReason || p.reviewNote}</div>}</td>
              <td className="text-right whitespace-nowrap">{p.status === "pending_approval" && ov?.canApprove && <>
                <Button onClick={() => { setPin(""); setActing({ p, kind: "approve" }) }}>Approve</Button>{" "}
                <Button variant="ghost" onClick={() => { setReason(""); setActing({ p, kind: "reject" }) }}>Reject</Button></>}</td>
            </tr>
          ))}
        </Table>
      )}

      <Modal open={!!acting} title={acting?.kind === "approve" ? `Approve ${acting.p.reference}` : `Reject ${acting?.p.reference ?? ""}`} onClose={() => setActing(null)}>
        {acting?.kind === "approve" ? <div className="grid gap-3 text-sm">
          <p>{money(acting.p.total, acting.p.sendCurrency)} leaves the business balance now. If the quote expired, today's rate is applied.</p>
          <Field label="Your PIN"><Input type="password" inputMode="numeric" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
          <Button disabled={pin.length < 4} onClick={() => run(async () => { await api(`/merchants/${id}/global-payouts/${acting.p.id}/approve`, { method: "POST", json: { pin } }); setActing(null) }, "Approved.")}>Approve payout</Button>
        </div> : acting && <div className="grid gap-3">
          <Field label="Reason (the requester sees it)"><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <Button variant="danger" disabled={reason.trim().length < 3} onClick={() => run(async () => { await api(`/merchants/${id}/global-payouts/${acting.p.id}/reject`, { method: "POST", json: { reason } }); setActing(null) }, "Rejected. Nothing was paid.")}>Reject</Button>
        </div>}
      </Modal>
    </>
  )
}
