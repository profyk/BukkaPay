import { useState } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { KeyRound, ShieldAlert, ShieldCheck } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Page, when } from "@/components/network/kit"
import { useToast } from "@/hooks/use-toast"
import { api } from "@/lib/api"
import { useAdminMe } from "@/lib/permissions"
import { ROLE_LABEL } from "@/hooks/use-admins"

const DANGEROUS = [
  "Deleting anything (users, admins, invites, payment links, plans, departments, board updates)",
  "Freezing users, wallets and cards; blocking wallets; cancelling cards",
  "Rejecting KYC or business verification",
  "Running, sending or cancelling settlements; confirming payouts; failing transfers; resolving escrows",
  "Approving or rejecting approval requests; changing money controls; retiring fees, limits or plans",
  "Publishing legal documents or changing company details; broadcasting to all users",
  "Changing another admin's role or access; revoking board members",
]

function weak(code: string) {
  return new Set(code).size === 1 || "0123456789".includes(code) || "9876543210".includes(code)
}

export default function SecurityPage() {
  const { data: me, isLoading } = useAdminMe()
  const qc = useQueryClient()
  const { toast } = useToast()
  const [code, setCode] = useState("")
  const [confirm, setConfirm] = useState("")
  const [otp, setOtp] = useState("")
  const [password, setPassword] = useState("")
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const usesOtp = !!me?.mfaEnabled
  const codeOk = /^\d{6,8}$/.test(code) && !weak(code)
  const ready = codeOk && code === confirm && (usesOtp ? /^\d{6}$/.test(otp) : password.length > 0)

  const save = async () => {
    if (!ready) return
    setSaving(true); setError(null)
    try {
      await api.post("/admin/auth/danger-code", usesOtp ? { code, otp } : { code, password })
      await qc.invalidateQueries({ queryKey: ["admin-me"] })
      setCode(""); setConfirm(""); setOtp(""); setPassword("")
      toast({ title: me?.dangerCodeSet ? "Danger code changed" : "Danger code set",
              description: "You'll be asked for it, with a reason, before any destructive action." })
    } catch (e: any) {
      setError(e?.response?.data?.error ?? e?.message ?? "Couldn't save your danger code")
    } finally {
      setSaving(false)
    }
  }

  return (
    <Page title="Security" subtitle="Your sign-in protection and the danger code that guards destructive actions.">
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><ShieldCheck className="h-5 w-5" /> Your account</CardTitle>
            <CardDescription>{me?.name} · {me?.email}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex items-center justify-between">
              <span>Role</span><Badge variant="secondary">{me?.role ? (ROLE_LABEL[me.role] ?? me.role) : "—"}</Badge>
            </div>
            <div className="flex items-center justify-between">
              <span>Authenticator (MFA)</span>
              {me?.mfaEnabled ? <Badge variant="success">On</Badge> : <Badge variant="destructive">Not set up</Badge>}
            </div>
            <div className="flex items-center justify-between">
              <span>Danger code</span>
              {isLoading ? "…" : me?.dangerCodeSet
                ? <Badge variant="success">Set {me.dangerCodeSetAt ? `· ${when(me.dangerCodeSetAt)}` : ""}</Badge>
                : <Badge variant="destructive">Not set</Badge>}
            </div>
            <div className="flex items-center justify-between">
              <span>Permissions</span><span className="text-muted-foreground">{me?.permissions?.length ?? 0}</span>
            </div>
          </CardContent>
        </Card>

        <Card className={!me?.dangerCodeSet ? "border-destructive/50" : undefined}>
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><KeyRound className="h-5 w-5" /> {me?.dangerCodeSet ? "Change danger code" : "Set your danger code"}</CardTitle>
            <CardDescription>6–8 digits, different from your PIN and passwords. Five wrong tries lock destructive actions for 15 minutes.</CardDescription>
          </CardHeader>
          <CardContent>
            <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save() }}>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="dc-new">New danger code</Label>
                  <Input id="dc-new" type="password" inputMode="numeric" autoComplete="new-password" maxLength={8}
                    className="font-mono tracking-[0.3em]" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
                  {code.length >= 6 && weak(code) && <p className="text-xs text-destructive">Too easy to guess</p>}
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="dc-confirm">Repeat it</Label>
                  <Input id="dc-confirm" type="password" inputMode="numeric" autoComplete="new-password" maxLength={8}
                    className="font-mono tracking-[0.3em]" value={confirm} onChange={(e) => setConfirm(e.target.value.replace(/\D/g, ""))} />
                  {confirm.length > 0 && confirm !== code && <p className="text-xs text-destructive">Doesn't match</p>}
                </div>
              </div>
              {usesOtp ? (
                <div className="space-y-1.5">
                  <Label htmlFor="dc-otp">Authenticator code</Label>
                  <Input id="dc-otp" inputMode="numeric" autoComplete="one-time-code" maxLength={6} className="font-mono w-40"
                    value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))} />
                </div>
              ) : (
                <div className="space-y-1.5">
                  <Label htmlFor="dc-pw">Your password</Label>
                  <Input id="dc-pw" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
                </div>
              )}
              {error && <p role="alert" className="text-sm font-medium text-destructive">{error}</p>}
              <Button type="submit" disabled={!ready || saving}>{saving ? "Saving…" : me?.dangerCodeSet ? "Change code" : "Set code"}</Button>
            </form>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><ShieldAlert className="h-5 w-5" /> What needs the danger code</CardTitle>
            <CardDescription>The server decides — every admin, every page. Each use is written to the audit log with your reason.</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="grid gap-2 text-sm sm:grid-cols-2">
              {DANGEROUS.map((d) => <li key={d} className="flex gap-2"><span className="text-destructive">•</span>{d}</li>)}
            </ul>
          </CardContent>
        </Card>
      </div>
    </Page>
  )
}
