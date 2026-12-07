"use client"

import Link from "next/link"
import { TopBar } from "@/components/portal-shell"
import { Badge, Card, Empty, Notice, PageHeader } from "@/components/ui"
import { useData, type Membership } from "@/lib/hooks"

const DEV_ROLES = ["owner", "admin", "manager"]

/** The organisations (BukkaPay businesses) this account belongs to. Integration access follows the business role. */
export default function OrgsPage() {
  const { data, error, loading } = useData<Membership[]>("/merchant-memberships")
  return (
    <div className="min-h-screen">
      <TopBar />
      <div className="mx-auto max-w-4xl space-y-6 px-4 py-8">
        <PageHeader title="Your organisations" subtitle="Each BukkaPay business is an organisation with its own credentials, webhooks and POS data." />
        {error && <Notice tone="error">{error}</Notice>}
        {loading ? <p className="text-sm text-ink-muted">Loading…</p> : data?.length ? (
          <div className="grid gap-3 sm:grid-cols-2">
            {data.map((m) => {
              const can = DEV_ROLES.includes(m.role)
              const inner = (
                <Card className={can ? "hover:border-brand-300" : "opacity-60"}>
                  <p className="font-semibold">{m.businessName}</p>
                  <p className="mt-1 text-sm text-ink-muted">Your role: {m.role} · {m.country} · {m.currency}</p>
                  <div className="mt-2 flex gap-2"><Badge value={`KYB ${m.kybStatus}`} />{!m.isActive && <Badge value="inactive" />}</div>
                  {!can && <p className="mt-2 text-xs text-ink-muted">Integration access needs the owner, admin or manager role.</p>}
                </Card>)
              return can ? <Link key={m.id} href={`/o/${m.id}`}>{inner}</Link> : <div key={m.id}>{inner}</div>
            })}
          </div>
        ) : <Empty>No organisations on this account. Create and verify a business in the merchant dashboard, or ask a business owner to invite you.</Empty>}
      </div>
    </div>
  )
}
