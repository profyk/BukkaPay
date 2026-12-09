import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Section, Stat, StatusBadge, useAction, useApi } from "@/components/network/kit"
import { Input } from "@/components/ui/input"
import { usePermissions } from "@/lib/permissions"

type Flag = {
  key: string; title: string; description: string | null; category: string; status: string; minKycLevel: number
  accountTypes: string[]; countries: string[]; currencies: string[]; platforms: string[]; message: string | null
  dependencyNote: string | null; updatedAt: string | null
}
type Provider = {
  code: string; name: string; type: string; status: string; mode: string; webhookStatus: string; hasAdapter: boolean
  implementation: Record<string, string>; credentials: { name: string; present: boolean }[]
  coverage: { country: string; status: string; capabilities: string[]; currencies: string[] }[]
}

const STATUS_HELP: Record<string, string> = {
  live: "Usable by everyone it applies to",
  coming_soon: "Shown, not usable",
  maintenance: "Temporarily unavailable",
  disabled: "Hidden",
}
// Areas in the order admins think about them; anything new lands in "Other".
const AREAS: [string, string][] = [
  ["accounts", "Accounts & onboarding"], ["payments", "Wallet & payments"], ["cards", "Cards"], ["trade", "Trade"],
  ["merchants", "Merchants & POS"], ["commerce", "Marketplace & subscriptions"], ["developers", "Developers"],
  ["lifestyle", "Lifestyle"], ["support", "Support"], ["providers", "Providers"],
]
const list = (v: string[]) => (v.length ? v.join(", ") : "Any")
const split = (v: string | undefined) => (v || "").split(/[\s,]+/).map((x) => x.trim()).filter(Boolean)

/** Feature flags (server-side availability) and the provider capability matrix. */
export default function FeaturesPage() {
  const perms = usePermissions()
  const canEdit = perms.can("network.manage")
  const flags = useApi<Flag[]>(["feature-flags"], "/admin/feature-flags")
  const caps = useApi<{ capabilities: string[]; providers: Provider[] }>(["provider-capabilities"], "/admin/providers/capabilities")
  const act = useAction([["feature-flags"]])
  const [editing, setEditing] = useState<Flag | null>(null)
  const [q, setQ] = useState("")
  const [statusFilter, setStatusFilter] = useState("")
  const all = flags.data ?? []
  const count = (st: string) => all.filter((f) => f.status === st).length
  const shown = all.filter((f) => (!statusFilter || f.status === statusFilter)
    && (!q.trim() || `${f.title} ${f.key} ${f.description ?? ""}`.toLowerCase().includes(q.trim().toLowerCase())))
  const known = new Set(AREAS.map(([k]) => k))
  const groups = [...AREAS, ["__other", "Other"] as [string, string]]
    .map(([k, label]) => ({ label, rows: shown.filter((f) => (k === "__other" ? !known.has(f.category) : f.category === k)) }))
    .filter((g) => g.rows.length)
  // One-click on / pause / off. The server still asks for the danger code and a reason (lib/danger.ts).
  const quick = (f: Flag, status: string, done: string) =>
    act.mutateAsync({ method: "patch", url: `/admin/feature-flags/${f.key}`, body: { status }, success: `${f.title} ${done}` }).catch(() => {})

  return (
    <Page title="Features & providers"
      subtitle="What is switched on, for whom and where — enforced by the server on every request. Turn a feature on only when its integration works, the partner has approved the activity, and compliance controls are in place. Changes ask for your danger code and a reason.">
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <Stat label="Features" value={all.length} />
        <Stat label="Live" value={count("live")} tone="good" />
        <Stat label="Paused" value={count("maintenance")} tone={count("maintenance") ? "warn" : undefined} />
        <Stat label="Coming soon" value={count("coming_soon")} />
        <Stat label="Switched off" value={count("disabled")} tone={count("disabled") ? "bad" : undefined} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Input placeholder="Search features…" value={q} onChange={(e) => setQ(e.target.value)} className="w-64" aria-label="Search features" />
        {[["", "All"], ["live", "Live"], ["maintenance", "Paused"], ["coming_soon", "Coming soon"], ["disabled", "Off"]].map(([v, label]) => (
          <Button key={label} size="sm" variant={statusFilter === v ? "default" : "outline"} onClick={() => setStatusFilter(v)}>{label}</Button>
        ))}
      </div>
      {flags.isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
      {!flags.isLoading && !groups.length && <p className="text-sm text-muted-foreground">No features match.</p>}
      {groups.map((g) => (
        <Section key={g.label} title={`${g.label} (${g.rows.length})`}>
        <DataTable rows={g.rows} loading={flags.isLoading} error={flags.error} rowKey={(f) => f.key}
            columns={[
              { header: "Feature", cell: (f) => <div><p className="font-semibold">{f.title}</p><p className="text-xs text-muted-foreground font-mono">{f.key}</p>{f.description && <p className="text-xs text-muted-foreground max-w-md">{f.description}</p>}</div> },
              { header: "Status", cell: (f) => <div><StatusBadge value={f.status} /><p className="text-xs text-muted-foreground">{STATUS_HELP[f.status]}</p></div> },
              { header: "Who / where", cell: (f) => <div className="text-xs space-y-0.5">
                  <p>Accounts: {list(f.accountTypes)}</p><p>Countries: {list(f.countries)}</p>
                  <p>Currencies: {list(f.currencies)}</p><p>Platforms: {list(f.platforms)}</p><p>KYC ≥ {f.minKycLevel}</p></div> },
              { header: "Depends on", cell: (f) => f.dependencyNote ? <p className="text-xs text-amber-700 dark:text-amber-300 max-w-xs">{f.dependencyNote}</p> : "—" },
              { header: "", className: "text-right", cell: (f) => canEdit ? (
                <div className="flex flex-wrap justify-end gap-1">
                  {f.status === "live" ? (
                    <>
                      <Button size="sm" variant="outline" disabled={act.isPending} title="Still listed, with your message, but not usable"
                        onClick={() => quick(f, "maintenance", "paused")}>Pause</Button>
                      <Button size="sm" variant="destructive" disabled={act.isPending} title="Hidden and unusable everywhere"
                        onClick={() => quick(f, "disabled", "switched off")}>Switch off</Button>
                    </>
                  ) : (
                    <Button size="sm" disabled={act.isPending} title={f.dependencyNote ? `Before turning on: ${f.dependencyNote}` : "Usable by everyone it applies to"}
                      onClick={() => quick(f, "live", "turned on")}>Turn on</Button>
                  )}
                  <Button size="sm" variant="outline" onClick={() => setEditing(f)}>Edit</Button>
                </div>
              ) : null },
            ]} />
        </Section>
      ))}

      <Section title="Provider capabilities (code × contract × credentials)">
        <p className="text-sm text-muted-foreground mb-3">
          A provider is used for something only when its adapter implements it, it is active in the right mode, its coverage in the
          country is live, and its credentials are present. Credentials are shown by name only.
        </p>
        <DataTable rows={caps.data?.providers} loading={caps.isLoading} error={caps.error} rowKey={(p) => p.code}
          columns={[
            { header: "Provider", cell: (p) => <div><p className="font-semibold">{p.name}</p><p className="text-xs text-muted-foreground">{p.code} · {p.type} · {p.mode}</p></div> },
            { header: "Status", cell: (p) => <StatusBadge value={p.status} /> },
            { header: "Code can", cell: (p) => p.hasAdapter
                ? <div className="flex flex-wrap gap-1 max-w-xs">{Object.entries(p.implementation).map(([cap, state]) => (
                    <span key={cap} className={`rounded px-1.5 py-0.5 text-xs ${state === "implemented" ? "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300" : state === "mock_only" ? "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300" : "bg-muted text-muted-foreground"}`}>
                      {cap.replace(/_/g, " ")}{state !== "implemented" ? ` (${state.replace("_", " ")})` : ""}</span>))}</div>
                : <span className="text-xs text-muted-foreground">No adapter</span> },
            { header: "Live in", cell: (p) => <div className="text-xs space-y-0.5">{p.coverage.length ? p.coverage.map((c) => (
                <p key={c.country}><b>{c.country}</b> {c.status}{c.currencies.length ? ` · ${c.currencies.join("/")}` : ""}</p>)) : "—"}</div> },
            { header: "Credentials", cell: (p) => p.credentials.length ? <div className="text-xs">{p.credentials.map((c) => (
                <p key={c.name} className={c.present ? "text-emerald-600" : "text-destructive"}>{c.present ? "✓" : "✗"} {c.name}</p>))}</div> : <span className="text-xs text-muted-foreground">—</span> },
          ]} />
      </Section>

      {editing && (
        <FormDialog open={!!editing} onOpenChange={(o) => !o && setEditing(null)} title={`Edit: ${editing.title}`}
          description={editing.dependencyNote ? `Before turning this on: ${editing.dependencyNote}` : "Leave a list empty to allow everyone."}
          initial={{
            status: editing.status, minKycLevel: String(editing.minKycLevel), countries: editing.countries.join(", "),
            currencies: editing.currencies.join(", "), platforms: editing.platforms.join(", "),
            accountTypes: editing.accountTypes.join(", "), message: editing.message ?? "",
          }}
          fields={[
            { name: "status", label: "Status", type: "select", required: true, options: Object.keys(STATUS_HELP).map((s) => ({ value: s, label: `${s.replace("_", " ")} — ${STATUS_HELP[s]}` })) },
            { name: "minKycLevel", label: "Minimum KYC level (0–3)", type: "number" },
            { name: "countries", label: "Countries (ISO codes)", placeholder: "ZA, BW — empty = any", help: "Customers outside these see “Not in your country”." },
            { name: "currencies", label: "Currencies", placeholder: "USD, ZAR — empty = any", help: "The customer must hold a wallet in one of them." },
            { name: "platforms", label: "Platforms", placeholder: "web, ios, android — empty = all", help: "Use this for app-store rules (e.g. web-only checkout)." },
            { name: "accountTypes", label: "Account types", placeholder: "personal, business" },
            { name: "message", label: "Message shown when unavailable", placeholder: "e.g. Back at 18:00" },
          ]}
          busy={act.isPending}
          onSubmit={(v) => act.mutateAsync({
            method: "patch", url: `/admin/feature-flags/${editing.key}`, success: "Feature updated",
            body: { status: v.status, minKycLevel: Number(v.minKycLevel || 0), countries: split(v.countries),
                    currencies: split(v.currencies), platforms: split(v.platforms).map((p) => p.toLowerCase()),
                    accountTypes: split(v.accountTypes).map((a) => a.toLowerCase()), message: v.message ?? "" },
          }).then(() => setEditing(null)).catch(() => {})} />
      )}
    </Page>
  )
}
