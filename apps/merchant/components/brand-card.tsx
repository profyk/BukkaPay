"use client"

/** Logo, brand colour and tagline: what customers see on checkout pages, QR payments and receipts. */
import Link from "next/link"
import { useEffect, useRef, useState } from "react"
import { api } from "@/lib/api"
import { useData } from "@/lib/hooks"
import { Button, Card, Field, Input, Notice } from "@/components/ui"

type Branding = { logoUrl: string | null; brandColor: string | null; tagline: string | null; customBrandingAllowed: boolean }
const TYPES = ["image/png", "image/jpeg", "image/webp"]

export function BrandCard({ merchantId, editable, businessName }: { merchantId: string; editable: boolean; businessName: string }) {
  const { data, reload } = useData<Branding>(`/merchants/${merchantId}/branding`)
  const [color, setColor] = useState("#7C3AED")
  const [tagline, setTagline] = useState("")
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ tone: "success" | "error"; text: string } | null>(null)
  const file = useRef<HTMLInputElement>(null)
  useEffect(() => { if (data) { setColor(data.brandColor ?? "#7C3AED"); setTagline(data.tagline ?? "") } }, [data])

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
    finally { setBusy(false) }
  }
  const upload = async (f: File) => {
    if (!TYPES.includes(f.type)) { setMsg({ tone: "error", text: "Upload a PNG, JPEG or WebP image." }); return }
    if (f.size > 1024 * 1024) { setMsg({ tone: "error", text: "Logos must be 1 MB or smaller." }); return }
    const b64 = await new Promise<string>((ok, bad) => {
      const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] ?? ""); r.onerror = () => bad(r.error); r.readAsDataURL(f)
    })
    await run(() => api(`/merchants/${merchantId}/branding/logo`, { method: "POST", json: { base64: b64, mimeType: f.type } }),
      "Logo updated. It now shows on your checkout links and QR payments.")
  }

  return (
    <Card className="lg:col-span-2">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><p className="font-semibold">Brand</p><p className="text-sm text-ink-muted">Your logo, colour and tagline on checkout pages, QR payments and receipts.</p></div>
      </div>
      {msg && <div className="mt-3"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      <div className="mt-4 grid gap-6 md:grid-cols-[auto_1fr]">
        <div className="flex flex-col items-center gap-2">
          <div className="flex h-24 w-24 items-center justify-center overflow-hidden rounded-2xl border border-line bg-surface dark:border-white/10 dark:bg-white/5">
            {data?.logoUrl ? <img src={data.logoUrl} alt={`${businessName} logo`} className="h-full w-full object-contain" />
              : <span className="font-display text-2xl font-semibold text-ink-muted">{businessName.slice(0, 2).toUpperCase()}</span>}
          </div>
          {editable && (
            <div className="flex gap-2">
              <input ref={file} type="file" accept={TYPES.join(",")} className="hidden" aria-label="Logo file"
                onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = "" }} />
              <Button type="button" variant="secondary" disabled={busy} onClick={() => file.current?.click()}>{data?.logoUrl ? "Change" : "Upload logo"}</Button>
              {data?.logoUrl && <Button type="button" variant="ghost" disabled={busy}
                onClick={() => run(() => api(`/merchants/${merchantId}/branding/logo`, { method: "DELETE" }), "Logo removed.")}>Remove</Button>}
            </div>
          )}
          <p className="text-xs text-ink-muted">PNG, JPEG or WebP · square · up to 1 MB</p>
        </div>
        <div className="space-y-3">
          {!data?.customBrandingAllowed && (
            <Notice tone="info">Brand colour and tagline on checkout come with plans that include custom branding.{" "}
              <Link className="font-semibold underline" href={`/m/${merchantId}/plan`}>See plans</Link></Notice>
          )}
          <fieldset disabled={!editable || busy || !data?.customBrandingAllowed} className="grid gap-3 sm:grid-cols-2">
            <Field label="Brand colour">
              <div className="flex items-center gap-2">
                <input type="color" value={color} onChange={(e) => setColor(e.target.value)} aria-label="Brand colour"
                  className="h-10 w-12 cursor-pointer rounded-lg border border-line bg-transparent dark:border-white/10" />
                <Input value={color} onChange={(e) => setColor(e.target.value)} className="font-mono" />
              </div>
            </Field>
            <Field label="Tagline (shown on checkout)"><Input value={tagline} maxLength={120} placeholder="Fresh bread daily since 1998"
              onChange={(e) => setTagline(e.target.value)} /></Field>
            <div className="sm:col-span-2 flex items-center justify-between gap-3">
              <div className="flex items-center gap-3 rounded-xl border border-line px-3 py-2 dark:border-white/10" aria-label="Checkout preview">
                <span className="h-8 w-8 rounded-lg" style={{ background: color }} />
                <div><p className="text-sm font-semibold">{businessName}</p><p className="text-xs text-ink-muted">{tagline || "Your tagline"}</p></div>
              </div>
              <Button type="button" onClick={() => run(() => api(`/merchants/${merchantId}/branding`, { method: "PATCH", json: { brandColor: color, tagline } }),
                "Brand saved.")}>Save brand</Button>
            </div>
          </fieldset>
        </div>
      </div>
    </Card>
  )
}
