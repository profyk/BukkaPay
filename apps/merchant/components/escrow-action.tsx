"use client"

/** Seller actions on an escrow: record shipping, prove delivery (starts the buyer's 72-hour window), add evidence, or
 *  open a dispute. Documents are references (tracking pages, delivery note numbers, uploaded file ids). */
import { useState } from "react"
import { api } from "@/lib/api"
import { Button, Field, Input, Modal, Notice } from "@/components/ui"

export type EscrowKind = "shipped" | "delivered" | "evidence" | "dispute"
const COPY: Record<EscrowKind, { title: string; help: string; cta: string }> = {
  shipped: { title: "Mark as shipped", help: "The buyer is told the goods are on the way. Add the courier's tracking number if you have one.", cta: "Mark shipped" },
  delivered: { title: "Prove delivery", help: "Add the signed delivery note, tracking proof or a clear description. The buyer then has 72 hours to confirm or dispute with evidence — otherwise the money is released to you automatically.", cta: "Submit proof" },
  evidence: { title: "Add evidence", help: "Photos, loading records, messages with the buyer — whatever shows what happened. BukkaPay's trade desk decides from both sides' evidence.", cta: "Add evidence" },
  dispute: { title: "Open a dispute", help: "Use this if something is wrong on the buyer's side. The money stays held until BukkaPay's trade desk decides.", cta: "Open dispute" },
}

export function EscrowAction({ merchantId, reference, kind, onClose, onDone }: {
  merchantId: string; reference: string; kind: EscrowKind | null; onClose: () => void; onDone: () => void
}) {
  const [note, setNote] = useState("")
  const [tracking, setTracking] = useState("")
  const [docs, setDocs] = useState("")
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  if (!kind) return null
  const c = COPY[kind]
  const documentIds = docs.split(/[\n,]+/).map((d) => d.trim()).filter(Boolean)
  const submit = async () => {
    setBusy(true); setErr(null)
    const base = `/merchants/${merchantId}/escrows/${reference}`
    try {
      if (kind === "shipped" || kind === "delivered") await api(`${base}/delivery`, { method: "POST", json: { stage: kind, note, tracking, documentIds } })
      else if (kind === "evidence") await api(`${base}/evidence`, { method: "POST", json: { note, documentIds } })
      else await api(`${base}/dispute`, { method: "POST", json: { reason: note, documentIds } })
      setNote(""); setTracking(""); setDocs(""); onDone(); onClose()
    } catch (e: any) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal open title={`${c.title} · ${reference}`} onClose={onClose}>
      <p className="text-sm text-ink-muted">{c.help}</p>
      {err && <div className="mt-3"><Notice tone="error">{err}</Notice></div>}
      <div className="mt-4 space-y-3">
        <Field label={kind === "dispute" ? "What's the problem?" : "Note"}>
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3}
            className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm dark:border-white/10 dark:bg-white/5" />
        </Field>
        {(kind === "shipped" || kind === "delivered") && <Field label="Tracking number"><Input value={tracking} onChange={(e) => setTracking(e.target.value)} /></Field>}
        <Field label="Documents" hint="Delivery note numbers, file ids or links — one per line"><textarea value={docs} onChange={(e) => setDocs(e.target.value)} rows={2}
          className="w-full rounded-xl border border-line bg-white px-3 py-2 text-sm dark:border-white/10 dark:bg-white/5" /></Field>
      </div>
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="secondary" onClick={onClose}>Cancel</Button>
        <Button disabled={busy} onClick={submit}>{busy ? "Saving…" : c.cta}</Button>
      </div>
    </Modal>
  )
}
