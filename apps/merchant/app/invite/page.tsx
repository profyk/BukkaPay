"use client"

/** Where the staff invite email lands: see the business and role, set a password (or use an existing Business
 *  account's password), and go straight into the business. */
import { Suspense, useEffect, useState } from "react"
import Link from "next/link"
import { useRouter, useSearchParams } from "next/navigation"
import { api, setToken } from "@/lib/api"
import { Button, Field, Input, Notice, PasswordInput } from "@/components/ui"
import { AuthShell } from "@/components/auth-shell"

type Invite = {
  businessName: string; logo: string | null; name: string; email: string; role: string; roleLabel: string
  roleSummary: string | null; status: "pending" | "active" | "removed" | "expired"; account: "none" | "business" | "personal"
  expiresAt: string | null
}

function strength(pw: string): string | null {
  if (pw.length < 10) return "At least 10 characters"
  if (!/[A-Za-z]/.test(pw) || !/\d/.test(pw)) return "Mix letters and numbers"
  return null
}

function AcceptInvite() {
  const router = useRouter()
  const token = useSearchParams().get("token") ?? ""
  const [invite, setInvite] = useState<Invite | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [name, setName] = useState("")
  const [password, setPassword] = useState("")
  const [confirm, setConfirm] = useState("")
  const [terms, setTerms] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!token) { setLoadError("This invite link is incomplete. Open it again from the email."); return }
    api<Invite>(`/public/staff-invites/${encodeURIComponent(token)}`)
      .then((i) => { setInvite(i); setName(i.name) })
      .catch((e) => setLoadError(e.message))
  }, [token])

  const isNew = invite?.account === "none"
  const problem = isNew ? (strength(password) ?? (password !== confirm ? "The passwords don't match" : !terms ? "Agree to the terms" : null))
    : password ? null : "Enter your password"
  const accept = async (e: React.FormEvent) => {
    e.preventDefault()
    if (problem) { setError(problem); return }
    setBusy(true); setError(null)
    try {
      const r = await api<{ token: string; merchantId: string }>(`/public/staff-invites/${encodeURIComponent(token)}/accept`, {
        method: "POST", json: { password, name: isNew ? name.trim() : undefined, acceptTerms: terms },
      })
      setToken(r.token)
      router.replace(`/m/${r.merchantId}`)
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }

  if (loadError) return <Notice tone="error">{loadError} <Link className="underline font-semibold" href="/login">Go to sign in</Link></Notice>
  if (!invite) return <p className="text-sm text-ink-muted">Opening your invite…</p>

  const closed = invite.status !== "pending" || invite.account === "personal"
  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        {invite.logo ? <img src={invite.logo} alt="" className="h-12 w-12 rounded-xl border border-line object-contain dark:border-white/10" />
          : <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-brand-600 text-lg font-bold text-white">{invite.businessName.slice(0, 1)}</div>}
        <div>
          <h1 className="font-display text-2xl font-semibold text-ink dark:text-white">Join {invite.businessName}</h1>
          <p className="text-sm text-ink-muted">as <strong>{invite.roleLabel}</strong>{invite.roleSummary ? ` — ${invite.roleSummary}` : ""}</p>
        </div>
      </div>

      {invite.status === "active" && <Notice tone="success">This invite has already been accepted. <Link className="underline font-semibold" href="/login">Sign in</Link></Notice>}
      {invite.status === "expired" && <Notice tone="warn">This invite has expired. Ask {invite.businessName} to send you a new one.</Notice>}
      {invite.status === "removed" && <Notice tone="warn">This invite was cancelled by {invite.businessName}.</Notice>}
      {invite.status === "pending" && invite.account === "personal" && (
        <Notice tone="warn">{invite.email} belongs to a personal BukkaPay account. Staff need a BukkaPay Business account — ask {invite.businessName} to invite a work email instead.</Notice>
      )}

      {!closed && (
        <form onSubmit={accept} className="space-y-4">
          <Field label="Email"><Input value={invite.email} disabled readOnly /></Field>
          {isNew ? (
            <>
              <Field label="Your name"><Input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" /></Field>
              <Field label="Choose a password" hint={strength(password) ?? "Looks good"}>
                <PasswordInput value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
              </Field>
              <Field label="Repeat the password"><PasswordInput value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" /></Field>
              <label className="flex items-start gap-2 text-sm text-ink-muted">
                <input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} className="mt-1" />
                <span>I agree to the <a className="underline" href="https://www.bukkapay.com/legal/merchant-terms" target="_blank" rel="noreferrer">Merchant Terms</a> and <a className="underline" href="https://www.bukkapay.com/legal/privacy-policy" target="_blank" rel="noreferrer">Privacy Policy</a>.</span>
              </label>
            </>
          ) : (
            <Field label="Your BukkaPay password" hint="You already have a BukkaPay Business account with this email.">
              <PasswordInput value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
            </Field>
          )}
          {error && <Notice tone="error">{error}</Notice>}
          <Button type="submit" className="w-full" disabled={busy}>{busy ? "Joining…" : isNew ? "Accept and set password" : "Accept and sign in"}</Button>
          {!isNew && <p className="text-center text-xs text-ink-muted">Forgot it? <Link className="underline" href="/login">Reset it on the sign-in page</Link>, then open this link again.</p>}
          {invite.expiresAt && <p className="text-center text-xs text-ink-muted">This invite expires {new Date(invite.expiresAt).toLocaleDateString()}.</p>}
        </form>
      )}
    </div>
  )
}

export default function InvitePage() {
  return (
    <AuthShell>
      <Suspense fallback={<p className="text-sm text-ink-muted">Opening your invite…</p>}>
        <AcceptInvite />
      </Suspense>
    </AuthShell>
  )
}
