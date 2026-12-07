"use client"

import { useParams } from "next/navigation"
import { Badge, Card, Empty, Notice, PageHeader, Table } from "@/components/ui"
import { useData } from "@/lib/hooks"

const MERCHANT_URL = process.env.NEXT_PUBLIC_MERCHANT_URL ?? "https://merchant.bukkapay.com"
type Member = { id?: string; name?: string; email?: string; role?: string; status?: string; [k: string]: unknown }

/** Who can work on this integration. Roles are the business's own (owner, admin, manager can manage credentials and
 *  webhooks); the owner invites and removes people in the merchant dashboard. */
export default function Team() {
  const { id } = useParams<{ id: string }>()
  const { data, error } = useData<Member[] | { staff: Member[] }>(`/merchants/${id}/staff`)
  const rows = Array.isArray(data) ? data : data?.staff ?? []
  return (
    <>
      <PageHeader title="Team" subtitle="Owners, admins and managers can manage credentials, webhooks and POS settings. Others can't open this portal for the organisation." />
      {error && <Notice tone="error">{error}</Notice>}
      <Card>
        {rows.length ? (
          <Table head={["Name", "Email", "Role", "Status"]}>
            {rows.map((m, i) => (
              <tr key={(m.id as string) ?? i} className="border-t">
                <td className="p-2">{m.name ?? "—"}</td><td className="p-2 text-xs">{m.email ?? "—"}</td>
                <td className="p-2"><Badge value={m.role ?? "—"} /></td><td className="p-2 text-xs">{m.status ?? ""}</td>
              </tr>))}
          </Table>) : <Empty>Only the owner so far.</Empty>}
        <p className="mt-3 text-sm text-ink-muted">Invite your POS developers in the <a className="underline" href={`${MERCHANT_URL}/businesses`}>merchant dashboard</a> → Staff, with the admin or manager role.</p>
      </Card>
    </>
  )
}
