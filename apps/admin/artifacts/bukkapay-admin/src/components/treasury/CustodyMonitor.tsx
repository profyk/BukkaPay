import { useState } from "react"
import { AlertTriangle, RefreshCw, ShieldCheck } from "lucide-react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Section, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"

type Log = {
  id: string; createdAt: string; trigger: string; status: string; usdLiabilities: string; targetCollateral: string
  rainBalance: string; yellowcardUsdBalance: string; collateralRatio: string; amount: string; balanceSource: string
  providerReference: string | null; note: string | null; completedAt: string | null
}
type Custody = {
  liabilities: Record<string, string>; usdLiabilities: string; targetCollateral: string; rainBalance: string
  yellowcard: Record<string, string>; collateralRatio: string; minRatio: string; targetPct: string
  usdCoverageGap: string; localGaps: Record<string, string>; source: string; sources: Record<string, string>
  mode: "auto" | "alert"; collateralAddress: string | null; collateralNetwork: string; logs: Log[]
}

const pct = (v: string | number) => `${(Number(v) * 100).toFixed(1)}%`

/**
 * Customer money (IB + LB ledger liabilities) vs. where it actually sits:
 * Yellow Card custody (local fiat + USDC) and Rain's pooled USDC collateral.
 */
export default function CustodyMonitor() {
  const q = useApi<Custody>(["treasury-custody"], "/admin/treasury/custody")
  const act = useAction([["treasury-custody"]])
  const [confirming, setConfirming] = useState<Log | null>(null)
  const c = q.data

  const ratio = Number(c?.collateralRatio ?? 1)
  const low = c ? ratio < Number(c.minRatio) : false
  const gap = c ? Number(c.usdCoverageGap) > 0 || Object.keys(c.localGaps).length > 0 : false
  const ccys = c ? Array.from(new Set([...Object.keys(c.liabilities), ...Object.keys(c.yellowcard)])).sort() : []

  return (
    <Section title="Custody & Rain collateral" actions={
      <div className="flex gap-2">
        <Button size="sm" variant="outline" onClick={() => q.refetch()}><RefreshCw className="w-4 h-4 mr-2" />Refresh</Button>
        <Button size="sm" disabled={act.isPending}
          onClick={() => act.mutate({ url: "/admin/treasury/rebalance", success: "Rebalance checked" })}>
          Rebalance now
        </Button>
      </div>
    }>
      {q.isLoading && <p className="text-sm text-muted-foreground">Loading custody…</p>}
      {c && (
        <div className="space-y-4">
          {(gap || low) && (
            <div className="flex gap-3 rounded-lg border border-red-300 bg-red-50 dark:bg-red-950/30 p-3 text-sm">
              <AlertTriangle className="w-5 h-5 text-red-600 shrink-0" />
              <div>
                {gap && <p className="font-semibold text-red-700 dark:text-red-300">
                  Safeguarding shortfall: customer balances exceed custody
                  {Number(c.usdCoverageGap) > 0 ? ` (USD ${money(c.usdCoverageGap, "USD")})` : ""}
                  {Object.entries(c.localGaps).map(([k, v]) => ` (${money(v, k)})`).join("")}.
                </p>}
                {low && <p>Rain collateral is at {pct(c.collateralRatio)} of target (alert below {pct(c.minRatio)}).
                  {c.mode === "alert" ? " Send USDC from Yellow Card, then confirm it below." : " The worker tops it up automatically."}</p>}
              </div>
            </div>
          )}
          {!gap && !low && (
            <div className="flex gap-2 items-center text-sm text-green-700 dark:text-green-400">
              <ShieldCheck className="w-4 h-4" />Customer money is fully covered and Rain's collateral is above its floor.
            </div>
          )}

          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <Stat label="USD liabilities (IB)" value={money(c.usdLiabilities, "USD")} />
            <Stat label={`Rain collateral target (${c.targetPct}%)`} value={money(c.targetCollateral, "USD")} />
            <Stat label="Rain USDC collateral" value={money(c.rainBalance, "USD")} tone={low ? "bad" : "good"} />
            <Stat label="Collateral ratio" value={pct(c.collateralRatio)} tone={low ? "bad" : "good"} />
          </div>

          <DataTable
            rows={ccys.map((k) => ({ ccy: k }))} rowKey={(r) => r.ccy}
            columns={[
              { header: "Currency", cell: (r) => <span className="font-semibold">{r.ccy}</span> },
              { header: "Customer balances (ledger)", className: "text-right tabular-nums", cell: (r) => money(c.liabilities[r.ccy] ?? 0, r.ccy) },
              { header: "Yellow Card custody", className: "text-right tabular-nums", cell: (r) => money(c.yellowcard[r.ccy] ?? 0, r.ccy) },
              { header: "Rain collateral", className: "text-right tabular-nums", cell: (r) => r.ccy === "USD" ? money(c.rainBalance, "USD") : "—" },
              {
                header: "Covered", className: "text-right", cell: (r) => {
                  const held = Number(c.yellowcard[r.ccy] ?? 0) + (r.ccy === "USD" ? Number(c.rainBalance) : 0)
                  const owed = Number(c.liabilities[r.ccy] ?? 0)
                  return <StatusBadge value={held >= owed ? "covered" : "short"} />
                },
              },
              { header: "Source", cell: (r) => <span className="text-xs text-muted-foreground">{c.sources[`yellowcard:${r.ccy}`] === "provider" ? "Custodian statement / API" : "Ledger book"}</span> },
            ]}
          />
          <p className="text-xs text-muted-foreground">
            Rain collateral address: {c.collateralAddress ? <span className="font-mono">{c.collateralAddress}</span> : "not set (RAIN_COLLATERAL_ADDRESS)"} on {c.collateralNetwork} ·
            Mode: <b>{c.mode === "auto" ? "automatic transfers" : "alert only (an admin sends USDC)"}</b> ·
            Provider balances come from the latest custodian snapshots; otherwise our ledger's book figure is shown.
          </p>

          <DataTable
            rows={c.logs} rowKey={(l) => l.id} empty="No rebalance checks yet."
            columns={[
              { header: "When", cell: (l) => when(l.createdAt) },
              { header: "Trigger", cell: (l) => <span className="capitalize">{l.trigger}</span> },
              { header: "Status", cell: (l) => <StatusBadge value={l.status} /> },
              { header: "Ratio", className: "tabular-nums", cell: (l) => pct(l.collateralRatio) },
              { header: "USDC to Rain", className: "text-right tabular-nums", cell: (l) => Number(l.amount) ? money(l.amount, "USD") : "" },
              { header: "Note", cell: (l) => <p className="max-w-md text-xs">{l.note}{l.providerReference ? ` · ref ${l.providerReference}` : ""}</p> },
              {
                header: "", className: "text-right", cell: (l) => ["pending", "alert"].includes(l.status) && !l.completedAt && Number(l.amount) > 0
                  ? <Button size="sm" variant="outline" onClick={() => setConfirming(l)}>Mark sent</Button> : null,
              },
            ]}
          />
        </div>
      )}
      <FormDialog
        open={!!confirming} onOpenChange={(o) => !o && setConfirming(null)} title="Confirm USDC sent to Rain"
        description={confirming ? `Books the transfer from Yellow Card custody to Rain collateral in the ledger. Suggested: ${money(confirming.amount, "USD")}.` : undefined}
        initial={{ amount: confirming?.amount ? Number(confirming.amount).toFixed(2) : "" }}
        fields={[
          { name: "reference", label: "Transfer reference / tx hash", required: true },
          { name: "amount", label: "Amount sent (USD)", type: "number", required: true },
        ]}
        busy={act.isPending} submitLabel="Confirm"
        onSubmit={(v) => act.mutate({ url: `/admin/treasury/rebalance/${confirming!.id}/complete`,
          body: { reference: v.reference, amount: String(v.amount) }, success: "Transfer booked" },
          { onSuccess: () => setConfirming(null) })}
      />
    </Section>
  )
}
