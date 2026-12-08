"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import { AuthShell } from "@/components/auth-shell"
import { EnvSwitch } from "@/components/portal-shell"
import { Button, Field, Input, Modal, Notice, PasswordInput } from "@/components/ui"
import Link from "next/link"
import { type Env, SANDBOX_CODE, api, getEnv, setToken } from "@/lib/api"

const MERCHANT_URL = process.env.NEXT_PUBLIC_MERCHANT_URL ?? "https://merchant.bukkapay.com"

/** Integration teams sign in with a BukkaPay Business account: the business owner, or a team member the owner
 *  invited with the "developer" capability (owner / admin / manager roles). New accounts confirm their email with the
 *  6-digit code. */
export default function LoginPage() {
  const router = useRouter()
  const [env, setE] = useState<Env>("production")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [code, setCode] = useState("")
  useEffect(() => setE(getEnv()), [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try {
      const res = await api<{ token: string; user: { email: string; verified?: boolean } }>(
        "/auth/login", { method: "POST", json: { email, password, app: "merchant" } })
      setToken(res.token)
      if (res.user?.verified === false) {
        api("/auth/otp/request", { method: "POST", json: { email: res.user.email } }).catch(() => {})
        setConfirm(res.user.email)
        return
      }
      router.replace("/orgs")
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }

  const verify = async (value: string) => {
    if (!confirm || value.length !== 6) return
    try {
      const res = await api<{ token?: string }>("/auth/otp/verify", { method: "POST", json: { email: confirm, code: value, app: "merchant" } })
      if (res?.token) setToken(res.token)
      router.replace("/orgs")
    } catch (e: any) { setError(e.message); setCode("") }
  }

  return (
    <AuthShell>
      <form onSubmit={submit} className="space-y-5">
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-display text-3xl font-semibold">Sign in</h2>
          <EnvSwitch />
        </div>
        <p className="text-sm text-ink-muted">
          Use your BukkaPay Business account{env === "sandbox" ? " on the sandbox (separate from production)" : ""}. Business owners can
          invite their POS team from the merchant dashboard (Staff); integration access needs the owner, admin or manager role.
        </p>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Email"><Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Password"><PasswordInput autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        <Button type="submit" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
        {env === "sandbox" ? (
          <p className="text-sm text-ink-muted">New to the sandbox? <Link className="font-medium text-brand-700 underline" href="/signup">Create a sandbox account</Link> — separate from
            production, test money only, every code is <strong>{SANDBOX_CODE}</strong>.</p>
        ) : (
          <p className="text-sm text-ink-muted">No business account yet? <a className="font-medium text-brand-700 underline" href={`${MERCHANT_URL}/signup`}>Create one</a>, verify the business, then come back here.
            To try things first, switch to Sandbox.</p>
        )}
      </form>
      <Modal open={!!confirm} title="Confirm your email" onClose={() => setConfirm(null)}>
        <div className="space-y-3">
          <p className="text-sm text-ink-muted">{env === "sandbox" ? <>Sandbox: no email is sent — enter <strong>{SANDBOX_CODE}</strong>.</>
            : <>We sent a 6-digit code to <strong>{confirm}</strong>.</>}</p>
          <Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} aria-label="6-digit code" className="text-center text-2xl tracking-[0.5em]"
            value={code} onChange={(e) => { const v = e.target.value.replace(/\D/g, "").slice(0, 6); setCode(v); if (v.length === 6) verify(v) }} />
        </div>
      </Modal>
    </AuthShell>
  )
}
