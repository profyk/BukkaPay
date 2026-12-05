import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"

type TopUp = {
  reference: string; status: string; amount: string; currency: string; credited: string | null; card: string | null
  acquirer: string; userId: string; reason: string | null; holderName: string | null; createdAt: string
  availableToSendAt: string | null
}
type Custodian = { id: string; name: string; countryCode: string; status: string; institutionType: string }
type Assignment = { custodianId: string; countryCode: string; currencyCode: string; role: string; status: string }
type Launch = {
  production: boolean; modes: Record<string, string | boolean>
  partners: { provider: string; ready: boolean; secrets: string }[]
  missingPlatformSecrets: Record<string, string[]>; safeguardingAccounts: string[]
  countries: { country: string; status: string; ready: boolean; missing: string[] }[]
  needsCodeFromPartnerDocs: Record<string, string>
}

const STATUSES = [
  { value: "review", label: "Needs review" },
  { value: "completed", label: "Completed" },
  { value: "charged_back", label: "Charged back" },
  { value: "refunded", label: "Refunded" },
  { value: "failed", label: "Failed" },
]
const ACQUIRERS = [
  { value: "dpo", label: "DPO Pay (Botswana & region)" },
  { value: "stitch_card", label: "Stitch cards (South Africa)" },
  { value: "stitch", label: "Stitch Instant EFT (South Africa)" },
]
const SAFEGUARDING_BANKS = /^(access bank|ecobank)/i

/** Card top-ups across Southern Africa, their review queue and chargebacks, acquirer settlements into the trust
 *  accounts, and the safeguarding banks' daily statements (Access Bank, Ecobank). */
export default function CardTopUpsPage() {
  const [status, setStatus] = useState("review")
  const rows = useApi<TopUp[]>(["card-topups", status], "/admin/card-topups", { status })
  const custodians = useApi<{ custodians: Custodian[]; assignments: Assignment[] }>(["custodians"], "/admin/network/custodians")
  const act = useAction([["card-topups"], ["custodians"]])
  const [chargeback, setChargeback] = useState<TopUp | null>(null)
  const [settlement, setSettlement] = useState(false)
  const [statement, setStatement] = useState<Custodian | null>(null)

  const launch = useApi<Launch>(["launch-readiness"], "/admin/launch/readiness")
  const banks = (custodians.data?.custodians ?? []).filter((c) => SAFEGUARDING_BANKS.test(c.name))
  const currenciesOf = (c: Custodian) => (custodians.data?.assignments ?? [])
    .filter((a) => a.custodianId === c.id).map((a) => `${a.currencyCode} (${a.role}, ${a.status})`).join(", ")

  return (
    <Page title="Card top-ups & safeguarding"
      subtitle="Card money in across Southern Africa (Stitch in South Africa, DPO Pay in Botswana and the region), and the trust accounts that hold customer money 1:1: Access Bank in Southern Africa, Ecobank in West and East Africa.">
      <Section title="Launch readiness">
        {launch.isLoading && <p className="text-sm text-muted-foreground">Checking…</p>}
        {launch.data && (
          <div className="grid gap-4 md:grid-cols-3 text-sm">
            <div>
              <p className="font-semibold mb-1">Partners (switch on when their secrets are set)</p>
              {launch.data.partners.map((p) => (
                <p key={p.provider}>{p.ready ? "✅" : "⬜"} {p.provider}{!p.ready && <span className="block text-xs text-muted-foreground">{p.secrets}</span>}</p>
              ))}
            </div>
            <div>
              <p className="font-semibold mb-1">Countries</p>
              {launch.data.countries.map((c) => (
                <p key={c.country}>{c.status === "live" ? "✅" : c.ready ? "🟡" : "⬜"} {c.country} · {c.status}
                  {c.missing.length > 0 && <span className="block text-xs text-muted-foreground">Missing: {c.missing.join(", ")}</span>}</p>
              ))}
            </div>
            <div>
              <p className="font-semibold mb-1">Missing platform secrets</p>
              {Object.keys(launch.data.missingPlatformSecrets).length === 0 ? <p>✅ None</p> :
                Object.entries(launch.data.missingPlatformSecrets).map(([g, names]) => (
                  <p key={g}>⬜ {g}: <span className="text-xs">{(names as string[]).join(", ")}</span></p>))}
              <p className="font-semibold mt-3 mb-1">Waiting on partner API docs</p>
              {Object.values(launch.data.needsCodeFromPartnerDocs).map((v) => <p key={v} className="text-xs">{v}</p>)}
            </div>
          </div>
        )}
      </Section>

      <Section title="Card top-ups" actions={
        <div className="flex flex-wrap gap-2">
          {STATUSES.map((s) => (
            <Button key={s.value} size="sm" variant={status === s.value ? "default" : "outline"} onClick={() => setStatus(s.value)}>{s.label}</Button>
          ))}
        </div>
      }>
        <DataTable
          rows={rows.data} loading={rows.isLoading} error={rows.error} rowKey={(r) => r.reference}
          empty={status === "review" ? "Nothing waiting for review." : "None yet."}
          columns={[
            { header: "When", cell: (r) => when(r.createdAt) },
            { header: "Reference", cell: (r) => <span className="font-mono text-xs">{r.reference}</span> },
            { header: "Amount", className: "text-right tabular-nums", cell: (r) => money(r.amount, r.currency) },
            { header: "Card", cell: (r) => <div><p>{r.card ?? "—"}</p><p className="text-xs text-muted-foreground">{r.holderName ?? ""}</p></div> },
            { header: "Acquirer", cell: (r) => r.acquirer },
            { header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
            { header: "Why", cell: (r) => <p className="max-w-xs text-xs">{r.reason ?? ""}</p> },
            { header: "", className: "text-right", cell: (r) => (
              <div className="flex justify-end gap-2">
                {r.status === "review" && <>
                  <Button size="sm" disabled={act.isPending} onClick={() => act.mutate({
                    url: `/admin/card-topups/${r.reference}/decision`, body: { decision: "credit", note: "Checked: genuine" },
                    success: "Credited to the wallet" })}>Credit</Button>
                  <Button size="sm" variant="outline" disabled={act.isPending} onClick={() => act.mutate({
                    url: `/admin/card-topups/${r.reference}/decision`, body: { decision: "refund", note: "Refused at review" },
                    success: "Refunded to the card" })}>Refund</Button>
                </>}
                {r.status === "completed" && (
                  <Button size="sm" variant="outline" onClick={() => setChargeback(r)}>Chargeback</Button>
                )}
              </div>
            ) },
          ]}
        />
      </Section>

      <Section title="Acquirer settlements" actions={<Button size="sm" onClick={() => setSettlement(true)}>Record settlement</Button>}>
        <p className="text-sm text-muted-foreground">
          When Stitch or DPO Pay pays card and bank top-ups into a trust account, record it here from their settlement
          statement. It moves the money from the acquirer clearing account into the trust account in the ledger; each
          statement reference can be recorded once.
        </p>
      </Section>

      <Section title="Safeguarding banks">
        <DataTable
          rows={banks} loading={custodians.isLoading} error={custodians.error} rowKey={(c) => c.id}
          empty="No safeguarding banks yet (run migrations 0068 and 0069)."
          columns={[
            { header: "Bank", cell: (c) => <p className="font-semibold">{c.name}</p> },
            { header: "Country", cell: (c) => c.countryCode },
            { header: "Currencies", cell: (c) => <span className="text-xs">{currenciesOf(c) || "—"}</span> },
            { header: "Status", cell: (c) => <StatusBadge value={c.status} /> },
            { header: "", className: "text-right", cell: (c) => <Button size="sm" variant="outline" onClick={() => setStatement(c)}>Record statement</Button> },
          ]}
        />
      </Section>

      <FormDialog open={!!chargeback} onOpenChange={(o) => !o && setChargeback(null)}
        title={`Chargeback on ${chargeback?.reference ?? ""}`}
        description="The cardholder's bank reversed this payment. We take it back from the wallet, flag the wallet, and book anything the wallet can't cover as a loss."
        fields={[
          { name: "amount", label: `Amount (${chargeback?.currency ?? ""})`, type: "number", placeholder: chargeback?.amount, help: "Leave empty for the full amount." },
          { name: "reason", label: "Reason (from the acquirer)", required: true },
        ]}
        submitLabel="Record chargeback" busy={act.isPending}
        onSubmit={(v) => chargeback && act.mutateAsync({ url: `/admin/card-topups/${chargeback.reference}/chargeback`,
          body: { amount: v.amount || undefined, reason: v.reason }, success: "Chargeback recorded" })} />

      <FormDialog open={settlement} onOpenChange={setSettlement} title="Record an acquirer settlement"
        description="Money the acquirer paid into the trust account, from its settlement statement."
        fields={[
          { name: "acquirer", label: "Acquirer", type: "select", options: ACQUIRERS, required: true },
          { name: "currency", label: "Currency", placeholder: "BWP", required: true },
          { name: "gross", label: "Gross amount", type: "number", required: true },
          { name: "fee", label: "Acquirer fee", type: "number", placeholder: "0" },
          { name: "statementReference", label: "Statement reference", required: true },
        ]}
        submitLabel="Record" busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: "/admin/card-topups/settlements",
          body: { ...v, currency: String(v.currency).toUpperCase(), fee: v.fee || "0" }, success: "Settlement recorded" })} />

      <FormDialog open={!!statement} onOpenChange={(o) => !o && setStatement(null)}
        title={`Statement balance: ${statement?.name ?? ""}`}
        description="The trust account balance on the bank's statement. Proof of reserve compares it with what customers are owed in that currency."
        fields={[
          { name: "currency", label: "Currency", placeholder: "BWP", required: true },
          { name: "balance", label: "Statement balance", type: "number", required: true },
          { name: "asOf", label: "Statement date and time (YYYY-MM-DDTHH:MM)", placeholder: new Date().toISOString().slice(0, 16), required: true },
          { name: "reference", label: "Statement reference" },
        ]}
        submitLabel="Record balance" busy={act.isPending}
        onSubmit={(v) => statement && act.mutateAsync({ url: "/admin/treasury/custodian-balances", body: {
          custodianId: statement.id, currency: String(v.currency).toUpperCase(), balance: Number(v.balance).toFixed(2),
          asOf: new Date(v.asOf).toISOString(), source: "statement", reference: v.reference || undefined,
        }, success: "Statement balance recorded" })} />
    </Page>
  )
}
