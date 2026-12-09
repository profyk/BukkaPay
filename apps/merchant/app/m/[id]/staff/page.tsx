"use client"

import { useState } from "react"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Notice, PageHeader, Select, Table } from "@/components/ui"

type Staff = {
  id: string; name: string; role: string; status: string; inviteCode?: string; linkedAt?: string
  email?: string | null; inviteSentAt?: string | null; inviteExpiresAt?: string | null; inviteSendCount?: number
}
type InviteResult = { staff: Staff; inviteLink: string; emailSent: boolean }
const ROLES: { value: string; label: string; help: string }[] = [
  { value: "admin", label: "Administrator", help: "Everything except payouts and ownership" },
  { value: "finance", label: "Finance", help: "Reports, refunds, settlements and payouts" },
  { value: "cashier", label: "Cashier", help: "Take payments with QR codes and links" },
  { value: "viewer", label: "Viewer", help: "Read-only" },
]
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

function inviteState(s: Staff): string {
  if (s.status !== "pending") return s.status
  if (s.inviteExpiresAt && new Date(s.inviteExpiresAt) < new Date()) return "expired"
  return s.email ? "invited" : "pending"
}

export default function StaffPage() {
  const { id } = useParams<{ id: string }>()
  const { data, error, reload } = useData<Staff[]>(`/merchants/${id}/staff`)
  const [name, setName] = useState("")
  const [email, setEmail] = useState("")
  const [role, setRole] = useState("cashier")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ tone: "error" | "success" | "info"; text: string } | null>(null)
  const [link, setLink] = useState<{ who: string; url: string } | null>(null)

  const result = (r: InviteResult) => {
    setLink({ who: r.staff.name, url: r.inviteLink })
    setMsg(r.emailSent
      ? { tone: "success", text: `Invite emailed to ${r.staff.email}. They click "Accept and set your password" — the link works once and expires in 7 days.` }
      : { tone: "info", text: `We couldn't email the invite right now. Copy the link below and send it to ${r.staff.name} yourself (WhatsApp, SMS…).` })
  }
  const invite = async () => {
    setBusy(true); setMsg(null); setLink(null)
    try {
      const r = await api<InviteResult>(`/merchants/${id}/staff`, { method: "POST", json: { name: name.trim(), email: email.trim(), role } })
      result(r); setName(""); setEmail(""); reload()
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) } finally { setBusy(false) }
  }
  const resend = async (s: Staff) => {
    setMsg(null); setLink(null)
    try { result(await api<InviteResult>(`/merchants/${id}/staff/${s.id}/resend`, { method: "POST" })); reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const changeRole = async (s: Staff, newRole: string) => {
    try { await api(`/merchants/${id}/staff/${s.id}`, { method: "PATCH", json: { role: newRole } }); reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const remove = async (s: Staff) => {
    if (!window.confirm(s.status === "pending" ? `Cancel the invite for ${s.name}? The link will stop working.` : `Remove ${s.name}'s access to this business?`)) return
    try { await api(`/merchants/${id}/staff/${s.id}`, { method: "DELETE" }); reload() }
    catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const copy = async () => {
    if (!link) return
    try { await navigator.clipboard.writeText(link.url); setMsg({ tone: "success", text: "Invite link copied." }) } catch { /* the link is on screen */ }
  }

  const ready = name.trim() && EMAIL.test(email.trim())
  return (
    <>
      <PageHeader title="Staff & permissions" subtitle="Invite people by email. They set their own password and sign in with their own account — the owner keeps full control." />
      <Card className="mb-6">
        <form onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void invite() }} className="grid gap-3 sm:grid-cols-4 items-end">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Thandi Mokoena" /></Field>
          <Field label="Work email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="thandi@yourshop.co.za" autoComplete="off" /></Field>
          <Field label="Role" hint={ROLES.find((r) => r.value === role)?.help}>
            <Select value={role} onChange={(e) => setRole(e.target.value)}>
              {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </Select>
          </Field>
          <Button type="submit" disabled={!ready || busy}>{busy ? "Sending…" : "Send invite"}</Button>
        </form>
        <p className="mt-3 text-xs text-ink-muted">They get an email from BukkaPay with an <strong>Accept and set your password</strong> button. New people choose a password; people who already have a BukkaPay Business account with that email use its password. The email must not belong to a personal BukkaPay account.</p>
      </Card>
      {msg && <div className="mb-3"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {link && (
        <Card className="mb-6">
          <p className="text-sm font-semibold">Invite link for {link.who}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <code className="flex-1 min-w-0 truncate rounded-lg bg-surface px-3 py-2 text-xs dark:bg-white/5">{link.url}</code>
            <Button variant="secondary" onClick={copy}>Copy link</Button>
          </div>
          <p className="mt-2 text-xs text-ink-muted">Only share it with {link.who}: anyone with the link can accept the invite. It works once and expires in 7 days.</p>
        </Card>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      {!data?.filter((s) => s.status !== "removed").length ? <Empty>No staff yet. Invite your first team member above.</Empty> : (
        <Table head={["Name", "Role", "Status", "Invite", "Joined", ""]}>
          {data.filter((s) => s.status !== "removed").map((s) => {
            const st = inviteState(s)
            return (
              <tr key={s.id}>
                <td className="px-4 py-3"><p className="font-medium">{s.name}</p>{s.email && <p className="text-xs text-ink-muted">{s.email}</p>}</td>
                <td className="px-4 py-3">
                  <Select value={s.role === "manager" ? "admin" : s.role} onChange={(e) => changeRole(s, e.target.value)} className="h-8 w-36">
                    {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                  </Select>
                </td>
                <td className="px-4 py-3"><Badge value={st} /></td>
                <td className="px-4 py-3 text-xs">
                  {st === "active" ? "—"
                    : s.email ? <>{s.inviteSentAt ? `Sent ${when(s.inviteSentAt)}` : "Not sent"}{(s.inviteSendCount ?? 0) > 1 ? ` (${s.inviteSendCount}×)` : ""}
                      {st === "expired" && <span className="block text-amber-700 dark:text-amber-300">Expired — send again</span>}</>
                    : <span className="font-mono">Code {s.inviteCode}</span>}
                </td>
                <td className="px-4 py-3">{when(s.linkedAt)}</td>
                <td className="px-4 py-3 text-right whitespace-nowrap">
                  {s.status === "pending" && s.email && <Button variant="ghost" onClick={() => resend(s)}>Send again</Button>}
                  <Button variant="ghost" onClick={() => remove(s)}>{s.status === "pending" ? "Cancel" : "Remove"}</Button>
                </td>
              </tr>
            )
          })}
        </Table>
      )}
    </>
  )
}
