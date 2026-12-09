import { useEffect, useRef, useState } from "react"
import { ShieldAlert } from "lucide-react"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { onDangerPrompt, type DangerAnswer, type DangerPrompt } from "@/lib/danger"

const MIN_REASON = 10

/** Mounted once in App. Opens whenever the API asks for the danger code. */
export function DangerCodeDialog() {
  const [prompt, setPrompt] = useState<DangerPrompt | null>(null)
  const [code, setCode] = useState("")
  const [reason, setReason] = useState("")
  const resolver = useRef<((a: DangerAnswer) => void) | null>(null)
  const lastReason = useRef("")
  // Shown when Confirm is pressed with something missing (the button used to stay greyed out with no explanation).
  const [problem, setProblem] = useState<string | null>(null)
  const reasonRef = useRef<HTMLTextAreaElement>(null)
  const codeRef = useRef<HTMLInputElement>(null)

  useEffect(() => onDangerPrompt((p, resolve) => {
    resolver.current?.(null)
    resolver.current = resolve
    setCode("")
    setProblem(null)
    // After a wrong code keep the reason the admin already wrote.
    setReason(p.error ? lastReason.current : "")
    setPrompt(p)
  }), [])

  const finish = (answer: DangerAnswer) => {
    resolver.current?.(answer)
    resolver.current = null
    setPrompt(null)
  }

  const ready = /^\d{6,8}$/.test(code) && reason.trim().length >= MIN_REASON
  const submit = () => {
    const short = MIN_REASON - reason.trim().length
    if (short > 0) {
      setProblem(`Write a reason of at least ${MIN_REASON} characters (${short} more) — it goes in the audit log.`)
      reasonRef.current?.focus()
      return
    }
    if (!/^\d{6,8}$/.test(code)) {
      setProblem(code ? "Your danger code is 6 to 8 digits." : "Enter your danger code (6 to 8 digits, set on the Security page).")
      codeRef.current?.focus()
      return
    }
    setProblem(null)
    lastReason.current = reason.trim()
    finish({ code, reason: reason.trim() })
  }

  const base = (import.meta.env.BASE_URL ?? "/").replace(/\/$/, "")

  return (
    <Dialog open={prompt !== null} onOpenChange={(open) => { if (!open) finish(null) }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <div className="mb-2 flex h-11 w-11 items-center justify-center rounded-full bg-destructive/10 text-destructive">
            <ShieldAlert className="h-6 w-6" />
          </div>
          <DialogTitle>{prompt?.setupRequired ? "Set your danger code first" : `${prompt?.action ?? "Confirm"} — danger code`}</DialogTitle>
          <DialogDescription>
            {prompt?.setupRequired
              ? "Actions that delete, block, cancel or publish need your personal danger code. You haven't set one yet."
              : "This can't simply be undone. Enter your personal danger code and say why — the reason is saved in the audit log."}
          </DialogDescription>
        </DialogHeader>

        {prompt?.setupRequired ? (
          <DialogFooter>
            <Button variant="outline" onClick={() => finish(null)}>Cancel</Button>
            <Button onClick={() => { finish(null); window.location.href = `${base}/security` }}>Go to Security</Button>
          </DialogFooter>
        ) : (
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); submit() }}>
            {(problem || prompt?.error) && (
              <p role="alert" className="rounded-md bg-destructive/10 px-3 py-2 text-sm font-medium text-destructive">{problem || prompt?.error}</p>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="danger-reason">Reason</Label>
              <Textarea ref={reasonRef} id="danger-reason" value={reason} onChange={(e) => { setReason(e.target.value); setProblem(null) }} rows={3} maxLength={500}
                placeholder="e.g. Customer reported card stolen — ticket #1042" autoFocus={!prompt?.error} />
              <p className="text-xs text-muted-foreground">{reason.trim().length < MIN_REASON ? `At least ${MIN_REASON} characters` : `${reason.trim().length}/500`}</p>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="danger-code">Danger code</Label>
              <Input ref={codeRef} id="danger-code" type="password" inputMode="numeric" autoComplete="off" maxLength={8} value={code}
                onChange={(e) => { setCode(e.target.value.replace(/\D/g, "")); setProblem(null) }} placeholder="6–8 digits" autoFocus={!!prompt?.error}
                className="font-mono tracking-[0.3em]" />
            </div>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => finish(null)}>Cancel</Button>
              <Button type="submit" variant="destructive" aria-disabled={!ready} className={ready ? "" : "opacity-70"}>Confirm</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
