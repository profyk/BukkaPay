"use client"

/** Bulk payouts: upload a CSV (payroll, suppliers), see every row checked, submit with your PIN. The owner's batch
 *  starts at once; a staff member's waits for the owner. Each row is paid as a normal global payout and is only
 *  marked completed when the bank or mobile-money provider confirms it. */
import { useState } from "react"
import { useParams } from "next/navigation"
import { API_URL, api, getToken } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Select, Stat, Table } from "@/components/ui"

type Item = {
  line: number; status: string; error: string | null; name: string; country: string | null; method: string | null
  account: string | null; amount: string | null; reference: string | null
  payout: { id: string; reference: string; status: string; statusLabel: string } | null
}
type Batch = {
  id: string; name: string; status: string; sourceCurrency: string; itemCount: number; validCount: number
  totalSend: string; totalFee: string; counts: Record<string, number>; createdAt: string | null
  rejectionReason: string | null; items?: Item[]; canApprove?: boolean
}
type Overview = { balances: { currency: string; balance: string }[]; canApprove: boolean; feature: { status: string; message: string | null } }

const STATUS_TEXT: Record<string, string> = {
  draft: "Checked, not submitted", pending_approval: "Waiting for the owner", processing: "Paying",
  completed: "Done", cancelled: "Cancelled", rejected: "Rejected",
}

async function download(path: string, filename: string) {
  const res = await fetch(`${API_URL}/api/v1${path}`, { headers: { Authorization: `Bearer ${getToken() ?? ""}` } })
  if (!res.ok) throw new Error(`Download failed (${res.status})`)
  const url = URL.createObjectURL(await res.blob())
  const a = Object.assign(document.createElement("a"), { href: url, download: filename })
  a.click()
  URL.revokeObjectURL(url)
}

export default function BulkPayoutsPage() {
  const { id } = useParams<{ id: string }>()
  const overview = useData<Overview>(`/merchants/${id}/global-payouts/overview`)
  const list = useData<Batch[]>(`/merchants/${id}/payout-batches`)
  const [openId, setOpenId] = useState<string | null>(null)
  const detail = useData<Batch>(openId ? `/merchants/${id}/payout-batches/${openId}` : null)
  const [name, setName] = useState("")
  const [currency, setCurrency] = useState("")
  const [file, setFile] = useState<File | null>(null)
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [acting, setActing] = useState<null | "submit" | "approve" | "reject">(null)
  const [pin, setPin] = useState("")
  const [skipInvalid, setSkipInvalid] = useState(false)
  const [reason, setReason] = useState("")

  const balances = overview.data?.balances ?? []
  const ccy = currency || balances[0]?.currency || ""
  const b = detail.data

  const run = async (fn: () => Promise<void>, ok?: string) => {
    setBusy(true); setMsg(null)
    try { await fn(); if (ok) setMsg({ tone: "success", text: ok }) }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
    finally { setBusy(false) }
  }
  const refresh = () => { list.reload(); detail.reload() }

  const upload = () => run(async () => {
    if (!file) throw new Error("Choose a CSV file")
    if (file.size > 512 * 1024) throw new Error("The file is too large (512 KB at most). Split it into several batches.")
    const created = await api<Batch>(`/merchants/${id}/payout-batches`, {
      method: "POST", json: { name, sourceCurrency: ccy, csv: await file.text() },
    })
    setOpenId(created.id); setName(""); setFile(null); list.reload()
  }, "File checked. Review the rows below, then submit.")

  const act = (kind: "submit" | "approve" | "reject") => run(async () => {
    const path = `/merchants/${id}/payout-batches/${b!.id}/${kind}`
    const json = kind === "reject" ? { reason } : { pin, skipInvalid }
    await api(path, { method: "POST", json })
    setActing(null); setPin(""); setReason(""); refresh()
  }, kind === "reject" ? "Batch rejected. Nothing was paid." : "Done. Rows are being paid; statuses update as providers confirm.")

  return (
    <>
      <PageHeader title="Bulk payouts" subtitle="Pay salaries, suppliers or agents in one go: upload a CSV, check every row, then submit with your PIN. Each payment is only marked completed when the bank or mobile-money provider confirms it." />
      {overview.data?.feature && overview.data.feature.status !== "available" && (
        <div className="mb-4"><Notice tone="warn">{overview.data.feature.message || "Global payouts aren't available for this business yet."}</Notice></div>
      )}
      {msg && <div className="mb-4" role="status"><Notice tone={msg.tone}>{msg.text}</Notice></div>}

      <Card className="mb-6">
        <h2 className="font-semibold mb-3">New batch</h2>
        <div className="grid sm:grid-cols-3 gap-3 items-end">
          <Field label="Batch name"><Input placeholder="e.g. March salaries" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Pay from">
            <Select value={ccy} onChange={(e) => setCurrency(e.target.value)}>
              {balances.map((x) => <option key={x.currency} value={x.currency}>{x.currency} balance · {x.balance}</option>)}
            </Select>
          </Field>
          <Field label="CSV file"><input aria-label="CSV file" type="file" accept=".csv,text/csv" className="block w-full text-sm" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button disabled={busy || !file || !name.trim() || !ccy} onClick={upload}>{busy ? "Checking…" : "Check file"}</Button>
          <Button variant="ghost" onClick={() => run(() => download(`/merchants/${id}/payout-batches/template.csv`, "bukkapay-bulk-payouts-template.csv"))}>Download template</Button>
        </div>
        <p className="text-xs text-ink-muted mt-3">Up to 500 rows. Amounts are in the currency you pay from. Nothing is paid until you submit.</p>
      </Card>

      {b && (
        <Card className="mb-6">
          <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
            <div>
              <h2 className="font-semibold text-lg">{b.name}</h2>
              <p className="text-sm text-ink-muted">{STATUS_TEXT[b.status] ?? b.status}{b.rejectionReason ? ` · ${b.rejectionReason}` : ""}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {b.status === "draft" && <Button onClick={() => { setPin(""); setSkipInvalid(false); setActing("submit") }}>Submit batch</Button>}
              {b.status === "draft" && <Button variant="ghost" onClick={() => run(async () => { await api(`/merchants/${id}/payout-batches/${b.id}/cancel`, { method: "POST" }); refresh() }, "Batch cancelled.")}>Cancel</Button>}
              {b.status === "pending_approval" && b.canApprove && <Button onClick={() => { setPin(""); setActing("approve") }}>Approve</Button>}
              {b.status === "pending_approval" && b.canApprove && <Button variant="ghost" onClick={() => setActing("reject")}>Reject</Button>}
              {b.status === "processing" && <Button variant="secondary" onClick={refresh}>Refresh</Button>}
              {(b.status === "completed" || b.status === "processing") && <Button variant="ghost" onClick={() => run(() => download(`/merchants/${id}/payout-batches/${b.id}/results.csv`, `bulk-payout-${b.id}.csv`))}>Download results</Button>}
            </div>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
            <Stat label="Rows ready" value={`${b.validCount} of ${b.itemCount}`} />
            <Stat label="Total" value={`${b.sourceCurrency} ${b.totalSend}`} />
            <Stat label="Fees" value={b.status === "draft" ? "At submission" : `${b.sourceCurrency} ${b.totalFee}`} />
            <Stat label="Paid / failed" value={`${b.counts.created ?? 0} / ${b.counts.failed ?? 0}`} />
          </div>
          {(b.counts.invalid ?? 0) > 0 && b.status === "draft" && (
            <div className="mb-4"><Notice tone="warn">{b.counts.invalid} row(s) have errors and won't be paid. Fix the file and check it again, or submit without them.</Notice></div>
          )}
          <Table head={["Line", "Recipient", "Account", "Amount", "Row", "Payment"]}>
            {(b.items ?? []).map((it) => (
              <tr key={it.line} className={it.status === "invalid" || it.status === "failed" ? "bg-red-50/60 dark:bg-red-500/5" : ""}>
                <td className="px-4 py-3 tabular-nums">{it.line}</td>
                <td className="px-4 py-3">{it.name || "—"}<div className="text-xs text-ink-muted">{[it.country, it.method === "mobile_wallet" ? "mobile money" : it.method, it.reference].filter(Boolean).join(" · ")}</div></td>
                <td className="px-4 py-3">{it.account ?? "—"}</td>
                <td className="px-4 py-3 tabular-nums">{it.amount ?? "—"}</td>
                <td className="px-4 py-3"><Badge value={it.status} />{it.error && <div className="text-xs text-red-700 dark:text-red-400 mt-1">{it.error}</div>}</td>
                <td className="px-4 py-3 text-xs">{it.payout ? <>{it.payout.statusLabel}<div className="text-ink-muted">{it.payout.reference}</div></> : "—"}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}

      <h2 className="font-semibold mb-3">Batches</h2>
      {list.error && <Notice tone="error">{list.error}</Notice>}
      {!list.data?.length ? <Empty>No bulk payouts yet.</Empty> : (
        <Table head={["Created", "Name", "Rows", "Total", "Status", ""]}>
          {list.data.map((x) => (
            <tr key={x.id}>
              <td className="px-4 py-3 whitespace-nowrap">{when(x.createdAt)}</td>
              <td className="px-4 py-3">{x.name}</td>
              <td className="px-4 py-3 tabular-nums">{x.validCount}/{x.itemCount}</td>
              <td className="px-4 py-3 tabular-nums">{x.sourceCurrency} {x.totalSend}</td>
              <td className="px-4 py-3"><Badge value={x.status} /></td>
              <td className="px-4 py-3 text-right"><Button variant="ghost" onClick={() => setOpenId(x.id)}>Open</Button></td>
            </tr>
          ))}
        </Table>
      )}

      <Modal open={acting === "submit" || acting === "approve"} title={acting === "approve" ? "Approve bulk payout" : "Submit bulk payout"} onClose={() => setActing(null)}>
        {b && <div className="space-y-4">
          <p className="text-sm">{b.validCount} payments · {b.sourceCurrency} {b.totalSend} plus fees, from your {b.sourceCurrency} balance.</p>
          {acting === "submit" && (b.counts.invalid ?? 0) > 0 && (
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={skipInvalid} onChange={(e) => setSkipInvalid(e.target.checked)} />Submit without the {b.counts.invalid} row(s) with errors</label>
          )}
          <Field label="Your PIN"><Input type="password" inputMode="numeric" autoComplete="off" value={pin} onChange={(e) => setPin(e.target.value)} /></Field>
          <Button className="w-full" disabled={busy || pin.length < 4} onClick={() => act(acting!)}>{busy ? "Working…" : acting === "approve" ? "Approve and pay" : "Submit batch"}</Button>
        </div>}
      </Modal>
      <Modal open={acting === "reject"} title="Reject bulk payout" onClose={() => setActing(null)}>
        <div className="space-y-4">
          <Field label="Reason (the uploader sees it)"><Input value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <Button className="w-full" disabled={busy || reason.trim().length < 3} onClick={() => act("reject")}>Reject</Button>
        </div>
      </Modal>
    </>
  )
}
