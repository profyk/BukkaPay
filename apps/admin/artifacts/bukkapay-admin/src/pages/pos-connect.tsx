import { useState } from "react"
import { Link } from "wouter"
import { Button } from "@/components/ui/button"
import { DataTable, Page, Section, Stat, StatusBadge, errorMessage, useApi, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"

/** POS Connect (merchant-presented dynamic QR at retail checkouts): adoption and volume per currency, integration
 *  approval / suspension and limits, transaction monitoring. Webhook deliveries and replays: Developer Platform. */

type CurrencyStats = { count: number; successful: number; failed: number; pending: number; expired: number; cancelled: number
  value: string; merchantFees: string; customerFees: string; refunds: string }
type Overview = { byCurrency: Record<string, CurrencyStats>; integrations: Record<string, number>; activeStores: number
  activeTerminals: number; webhooks: Record<string, number> }
type Integration = { id: string; merchantId: string; merchant: string; kybStatus: string; status: string; posVendor: string | null
  allowedCurrencies: string[]; qrTtlSeconds: number; perPaymentLimit: string | null; dailyLimit: string | null; stores: number
  terminals: number; statusReason: string | null; approvedAt: string | null }
type Tx = { transactionId: string; merchant: string; merchantReference: string; storeId: string; terminalId: string; amount: string
  currency: string; debitCurrency: string | null; debitAmount: string | null; fxRate: string | null; status: string
  paidAt: string | null; createdAt: string; refundedAmount: string; merchantFee: string; customerFee: string; settlementReference: string | null }

const iso = (d: Date) => d.toISOString().slice(0, 10)

export default function PosConnectAdminPage() {
  const { toast } = useToast()
  const [period, setPeriod] = useState({ start: iso(new Date(Date.now() - 29 * 864e5)), end: iso(new Date()) })
  const [mode, setMode] = useState("live")
  const overview = useApi<Overview>(["pos-overview", period, mode], "/admin/pos/overview", { period_start: period.start, period_end: period.end, mode })
  const integrations = useApi<Integration[]>(["pos-integrations"], "/admin/pos/integrations")
  const [txFilter, setTxFilter] = useState({ status: "", currency: "", q: "" })
  const txs = useApi<Tx[]>(["pos-transactions", txFilter, mode], "/admin/pos/transactions",
    { status: txFilter.status || undefined, currency: txFilter.currency || undefined, q: txFilter.q || undefined, mode })
  const [edit, setEdit] = useState<Integration | null>(null)
  const [form, setForm] = useState({ reason: "", currencies: "", perPayment: "", daily: "", ttl: "" })

  const update = async (i: Integration, body: Record<string, unknown>, ok: string) => {
    try { await api.patch(`/admin/pos/integrations/${i.id}`, body); toast({ title: ok }); integrations.refetch(); overview.refetch(); setEdit(null) }
    catch (e) { toast({ title: "Not saved", description: errorMessage(e), variant: "destructive" }) }
  }
  const o = overview.data
  return (
    <Page title="POS Connect" subtitle="Retail checkouts that accept BukkaPay through merchant-presented dynamic QR. Totals are per currency — never added across currencies.">
      <Section title="Period">
        <div className="flex flex-wrap gap-3 items-end text-sm">
          <label>From<input aria-label="From" type="date" className="block h-9 rounded-md border bg-background px-2" value={period.start} onChange={(e) => setPeriod({ ...period, start: e.target.value })} /></label>
          <label>To<input aria-label="To" type="date" className="block h-9 rounded-md border bg-background px-2" value={period.end} onChange={(e) => setPeriod({ ...period, end: e.target.value })} /></label>
          <label>Mode<select aria-label="Mode" className="block h-9 rounded-md border bg-background px-2" value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="live">Live</option><option value="test">Sandbox (test keys)</option></select></label>
        </div>
      </Section>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat label="Active integrations" value={o?.integrations?.active ?? 0} />
        <Stat label="Awaiting approval" value={o?.integrations?.pending_approval ?? 0} tone={o?.integrations?.pending_approval ? "warn" : undefined} />
        <Stat label="Active stores / tills" value={`${o?.activeStores ?? 0} / ${o?.activeTerminals ?? 0}`} />
        <Stat label="Webhooks failed" value={o?.webhooks?.failed ?? 0} tone={o?.webhooks?.failed ? "bad" : "good"} />
      </div>
      <Section title="Volume by currency">
        <DataTable rows={o ? Object.entries(o.byCurrency).map(([ccy, v]) => ({ ccy, ...v })) : undefined} loading={overview.isLoading} error={overview.error}
          rowKey={(r) => r.ccy} empty="No POS payments in this period."
          columns={[
            { header: "Currency", cell: (r) => <b>{r.ccy}</b> },
            { header: "Payments", cell: (r) => `${r.successful} paid · ${r.pending} pending · ${r.failed + r.expired + r.cancelled} not paid` },
            { header: "Paid value", cell: (r) => r.value },
            { header: "Merchant fees", cell: (r) => r.merchantFees },
            { header: "Customer fees", cell: (r) => r.customerFees },
            { header: "Refunds", cell: (r) => r.refunds },
          ]} />
        <p className="text-xs text-muted-foreground mt-2">Fees come from the fee rules "pos_payment" (merchant) and "pos_customer_fee" (customer) under <Link className="underline" href="/fees">Fees &amp; Limits</Link>; none configured means no fee. Webhook delivery history and replays: <Link className="underline" href="/developer">Developer Platform</Link>.</p>
      </Section>
      <Section title="Integrations">
        <DataTable rows={integrations.data} loading={integrations.isLoading} error={integrations.error} rowKey={(i) => i.id} empty="No merchant has applied yet."
          columns={[
            { header: "Merchant", cell: (i) => <span className="text-xs"><b>{i.merchant}</b><br />KYB {i.kybStatus} · {i.posVendor ?? "POS not stated"}</span> },
            { header: "Status", cell: (i) => <span className="text-xs"><StatusBadge value={i.status} />{i.statusReason ? <><br />{i.statusReason}</> : null}</span> },
            { header: "Stores / tills", cell: (i) => `${i.stores} / ${i.terminals}` },
            { header: "Limits", cell: (i) => <span className="text-xs">{i.allowedCurrencies.join(", ") || "settlement currency"} · TTL {i.qrTtlSeconds}s<br />{i.perPaymentLimit ?? "—"} per payment · {i.dailyLimit ?? "—"} a day</span> },
            { header: "", cell: (i) => (
              <div className="flex flex-wrap gap-1">
                {i.status !== "active" && <Button size="sm" onClick={() => update(i, { status: "active" }, "Integration activated")}>Approve</Button>}
                <Button size="sm" variant="outline" onClick={() => { setEdit(i); setForm({ reason: "", currencies: i.allowedCurrencies.join(","),
                  perPayment: i.perPaymentLimit ?? "", daily: i.dailyLimit ?? "", ttl: String(i.qrTtlSeconds) }) }}>Edit</Button>
              </div>) },
          ]} />
      </Section>
      {edit && (
        <Section title={`Edit ${edit.merchant}`} actions={<Button size="sm" variant="ghost" onClick={() => setEdit(null)}>Close</Button>}>
          <div className="flex flex-wrap gap-2 items-end text-sm">
            <label>Currencies<input aria-label="Currencies" className="block h-9 w-32 rounded-md border bg-background px-2" value={form.currencies} onChange={(e) => setForm({ ...form, currencies: e.target.value })} /></label>
            <label>Per payment<input aria-label="Per payment limit" className="block h-9 w-32 rounded-md border bg-background px-2" value={form.perPayment} onChange={(e) => setForm({ ...form, perPayment: e.target.value })} /></label>
            <label>Per day<input aria-label="Daily limit" className="block h-9 w-32 rounded-md border bg-background px-2" value={form.daily} onChange={(e) => setForm({ ...form, daily: e.target.value })} /></label>
            <label>QR lifetime (s)<input aria-label="QR lifetime" className="block h-9 w-24 rounded-md border bg-background px-2" value={form.ttl} onChange={(e) => setForm({ ...form, ttl: e.target.value })} /></label>
            <Button size="sm" onClick={() => update(edit, { allowedCurrencies: form.currencies.split(",").map((c) => c.trim()).filter(Boolean),
              perPaymentLimit: form.perPayment || null, dailyLimit: form.daily || null, qrTtlSeconds: Number(form.ttl) || 180 }, "Limits saved")}>Save limits</Button>
          </div>
          <div className="flex flex-wrap gap-2 items-end mt-3 text-sm">
            <label className="flex-1">Reason (shown to the merchant)<input aria-label="Reason" className="block h-9 w-full rounded-md border bg-background px-2" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></label>
            <Button size="sm" variant="destructive" disabled={!form.reason.trim()} onClick={() => update(edit, { status: "suspended", reason: form.reason }, "Integration suspended")}>Suspend</Button>
            <Button size="sm" variant="outline" disabled={!form.reason.trim()} onClick={() => update(edit, { status: "rejected", reason: form.reason }, "Application rejected")}>Reject</Button>
          </div>
        </Section>
      )}
      <Section title="Transactions">
        <div className="flex flex-wrap gap-2 mb-2 text-sm">
          <select aria-label="Status" className="h-9 rounded-md border bg-background px-2" value={txFilter.status} onChange={(e) => setTxFilter({ ...txFilter, status: e.target.value })}>
            <option value="">Any status</option>{["qr_generated", "pending_customer", "successful", "expired", "cancelled", "partially_refunded", "refunded"].map((s) => <option key={s}>{s}</option>)}</select>
          <input aria-label="Currency" placeholder="Currency" className="h-9 w-24 rounded-md border bg-background px-2" value={txFilter.currency} onChange={(e) => setTxFilter({ ...txFilter, currency: e.target.value.toUpperCase() })} />
          <input aria-label="Search" placeholder="Transaction or merchant reference" className="h-9 w-72 rounded-md border bg-background px-2" value={txFilter.q} onChange={(e) => setTxFilter({ ...txFilter, q: e.target.value })} />
        </div>
        <DataTable rows={txs.data} loading={txs.isLoading} error={txs.error} rowKey={(t) => t.transactionId} empty="No transactions."
          columns={[
            { header: "When", cell: (t) => <span className="text-xs">{when(t.paidAt ?? t.createdAt)}</span> },
            { header: "Transaction", cell: (t) => <span className="text-xs"><span className="font-mono">{t.transactionId}</span><br />{t.merchantReference}</span> },
            { header: "Merchant / store / till", cell: (t) => <span className="text-xs">{t.merchant}<br />{t.storeId} / {t.terminalId}</span> },
            { header: "Amount", cell: (t) => `${t.currency} ${t.amount}` },
            { header: "Wallet debit", cell: (t) => <span className="text-xs">{t.debitAmount ? `${t.debitCurrency} ${t.debitAmount}` : "—"}{t.fxRate ? <><br />rate {t.fxRate}</> : null}</span> },
            { header: "Fees", cell: (t) => <span className="text-xs">m {t.merchantFee} · c {t.customerFee}</span> },
            { header: "Status", cell: (t) => <span className="text-xs"><StatusBadge value={t.status} />{Number(t.refundedAmount) > 0 ? <><br />refunded {t.refundedAmount}</> : null}</span> },
          ]} />
      </Section>
    </Page>
  )
}
