"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import { AuthShell } from "@/components/auth-shell"
import { ProfileFields, missingFields, profileComplete, useCountryList, type Profile } from "@/components/account-forms"
import { Button, Field, Input, Notice, PasswordInput } from "@/components/ui"
import { SANDBOX_CODE, api, getEnv, sandboxAvailable, setEnv, setToken } from "@/lib/api"

/** Sandbox-only sign-up: a Business account on the sandbox, confirmed with the fixed sandbox code. Production
 *  accounts are created in the merchant dashboard, never here. */
export default function SandboxSignup() {
  const router = useRouter()
  const [ready, setReady] = useState(false)
  useEffect(() => {
    if (!sandboxAvailable()) { router.replace("/login"); return }
    if (getEnv() !== "sandbox") setEnv("sandbox")
    setReady(true)
  }, [router])
  return ready ? <SignupForm /> : null  // the form (and its country list) only once the sandbox is selected
}

function SignupForm() {
  const router = useRouter()
  const { countries } = useCountryList()
  const [name, setName] = useState("")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [profile, setProfile] = useState<Profile>({ username: "", phone: "", residenceCountry: "" })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const strong = password.length >= 8 && /[A-Za-z]/.test(password) && /\d/.test(password)
  const emailOk = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())
  const ok = name.trim() && emailOk && strong && profileComplete(profile)
  const missing = missingFields(profile, { "your name": !!name.trim(), "a valid email": emailOk,
    "a password (8+ characters with letters and numbers)": strong })

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!ok) return
    setBusy(true); setError(null)
    const dial = countries.find((c) => c.code === profile.residenceCountry)?.dialCode ?? undefined
    try {
      const res = await api<{ token: string; user: { email: string } }>("/auth/signup", { method: "POST", json: {
        name: name.trim(), email: email.trim().toLowerCase(), username: profile.username.trim(), password,
        phone: profile.phone.replace(/\D/g, ""), countryCode: dial, residenceCountry: profile.residenceCountry,
        acceptTerms: true, app: "merchant" } })
      setToken(res.token)
      await api("/auth/email/verify", { method: "POST", json: { email: res.user.email, token: SANDBOX_CODE } })
      router.replace("/orgs")
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }

  return (
    <AuthShell>
      <form onSubmit={submit} className="space-y-5">
        <div>
          <p className="text-xs font-bold tracking-widest text-amber-700">SANDBOX</p>
          <h1 className="font-display text-3xl font-semibold">Create a sandbox account</h1>
          <p className="mt-1 text-sm text-ink-muted">A separate BukkaPay with test money only. Use made-up details — never real identity
            documents. Your production account is unaffected.</p>
        </div>
        {error && <Notice tone="error">{error}</Notice>}
        <Field label="Your name"><Input autoComplete="name" value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Email"><Input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <ProfileFields value={profile} onChange={setProfile} countries={countries} />
        <Field label="Password"><PasswordInput autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        <Button type="submit" className="w-full" disabled={!ok || busy}>{busy ? "Creating…" : "Create sandbox account"}</Button>
        {!ok && missing.length > 0 && <p className="text-xs text-ink-muted">Still needed: {missing.join(", ")}.</p>}
        <p className="text-sm text-ink-muted">Have one? <Link className="underline" href="/login">Sign in</Link></p>
      </form>
    </AuthShell>
  )
}
