"use client"

import { useParams } from "next/navigation"
import { Badge, Card, Empty, Notice, PageHeader, Stat, Table } from "@/components/ui"
import { when } from "@/lib/format"
import { useData } from "@/lib/hooks"

type Usage = { days: { day: string; requests: number; errors: number }[]
  recent: { at: string; method: string; path: string; status: number; ms: number; key: string | null; error: string | null }[] }

/** API requests made with this organisation's keys (method, path, status, time — never bodies or secrets). */
export default function Activity() {
  const { id } = useParams<{ id: string }>()
  const { data, error } = useData<{ usage: Usage }>(`/merchants/${id}/developer`)
  const u = data?.usage
  const total = u?.days.reduce((n, d) => n + d.requests, 0) ?? 0
  const errors = u?.days.reduce((n, d) => n + d.errors, 0) ?? 0
  const pos = u?.recent.filter((r) => r.path.includes("/pos/")) ?? []
  const avg = pos.length ? Math.round(pos.reduce((n, r) => n + r.ms, 0) / pos.length) : null
  return (
    <>
      <PageHeader title="Activity" subtitle="Requests your keys made in the last 30 days." />
      {error && <Notice tone="error">{error}</Notice>}
      <div className="grid gap-3 sm:grid-cols-4">
        <Stat label="Requests (30 days)" value={total} />
        <Stat label="Successful" value={total - errors} />
        <Stat label="Failed (4xx / 5xx)" value={errors} />
        <Stat label="Avg POS response (recent)" value={avg !== null ? `${avg} ms` : "—"} />
      </div>
      <Card>
        {u?.recent.length ? (
          <Table head={["When", "Request", "Status", "Time", "Key", "Error"]}>
            {u.recent.map((r, i) => (
              <tr key={i} className="border-t">
                <td className="p-2 text-xs">{when(r.at)}</td>
                <td className="p-2 font-mono text-xs">{r.method} {r.path}</td>
                <td className="p-2"><Badge value={String(r.status)} /></td>
                <td className="p-2 text-xs">{r.ms} ms</td>
                <td className="p-2 font-mono text-xs">{r.key ?? "—"}</td>
                <td className="p-2 text-xs">{r.error ?? ""}</td>
              </tr>))}
          </Table>
        ) : <Empty>No API requests yet.</Empty>}
      </Card>
    </>
  )
}
