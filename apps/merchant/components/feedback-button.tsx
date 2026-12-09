"use client"

/** "Send feedback" from anywhere in the merchant dashboard: ideas, bugs, complaints, praise, or a rating. Goes straight
 *  to the BukkaPay team (Admin → Feedback & Ratings), who can reply in the app. */
import { useState } from "react"
import { api } from "@/lib/api"
import { Button, Modal, Notice } from "@/components/ui"

const KINDS = [["idea", "Idea"], ["bug", "Something's broken"], ["complaint", "Complaint"], ["praise", "Praise"]] as const

export function FeedbackButton({ merchantId, className = "" }: { merchantId: string; className?: string }) {
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<(typeof KINDS)[number][0]>("idea")
  const [rating, setRating] = useState(0)
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const send = async () => {
    setBusy(true); setMsg(null)
    try {
      if (rating) await api(`/merchants/${merchantId}/feedback`, { method: "POST", json: { kind: "rating", rating, context: { page: location.pathname } } })
      if (message.trim()) await api(`/merchants/${merchantId}/feedback`, { method: "POST", json: { kind, message: message.trim(), context: { page: location.pathname } } })
      setMsg({ tone: "success", text: "Thank you — this goes straight to the BukkaPay team." }); setMessage(""); setRating(0)
    } catch (e: any) { setMsg({ tone: "error", text: e.message }) } finally { setBusy(false) }
  }
  return (
    <>
      <button className={`text-xs font-semibold text-brand-700 hover:underline dark:text-brand-300 ${className}`} onClick={() => { setOpen(true); setMsg(null) }}>Send feedback</button>
      <Modal open={open} title="Help us improve BukkaPay" onClose={() => setOpen(false)}>
        {msg && <div className="mb-3"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
        <p className="text-sm text-ink-muted">How is BukkaPay working for your business?</p>
        <div className="mt-2 flex gap-1" role="radiogroup" aria-label="Rating">
          {[1, 2, 3, 4, 5].map((n) => (
            <button key={n} type="button" role="radio" aria-checked={rating === n} aria-label={`${n} stars`} onClick={() => setRating(n)}
              className={`text-2xl leading-none ${n <= rating ? "text-amber-400" : "text-ink-muted/40"}`}>★</button>
          ))}
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          {KINDS.map(([k, label]) => (
            <button key={k} type="button" onClick={() => setKind(k)}
              className={`rounded-full border px-3 py-1.5 text-xs font-semibold ${kind === k ? "border-brand-600 bg-brand-600 text-white" : "border-line text-ink dark:border-white/10 dark:text-white"}`}>{label}</button>
          ))}
        </div>
        <textarea value={message} onChange={(e) => setMessage(e.target.value)} rows={4} placeholder="What should we add, fix or keep doing?"
          className="mt-3 w-full rounded-xl border border-line bg-white px-3 py-2 text-sm dark:border-white/10 dark:bg-white/5" aria-label="Feedback" />
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="secondary" onClick={() => setOpen(false)}>Close</Button>
          <Button disabled={busy || (!rating && message.trim().length < 3)} onClick={send}>{busy ? "Sending…" : "Send"}</Button>
        </div>
      </Modal>
    </>
  )
}
