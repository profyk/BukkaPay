"use client"

import { useState } from "react"
import Link from "next/link"
import { useParams } from "next/navigation"
import { api } from "@/lib/api"
import { can, useData } from "@/lib/hooks"
import { money, when } from "@/lib/format"
import { Badge, Button, Card, Empty, Field, Input, Modal, Notice, PageHeader, Select, Stat } from "@/components/ui"
import { useMerchant } from "@/components/merchant-context"

type Plan = { id: string; name: string; price: string; currency: string; interval: string; intervalCount: number; every: string | null; trialDays: number; active: boolean }
type Product = {
  id: string; name: string; tagline: string | null; description: string; type: "one_time" | "subscription"; currency: string
  status: string; categoryId: string; deliveryMethod: string; deliveryDetails: string | null; refundDays: number
  refundPolicy: string; termsUrl: string | null; logoUrl: string | null; reviewNote: string | null; plans: Plan[]
}
type Overview = {
  feature: { status: string; message: string | null }; kybStatus: string; role: string
  seller: { status: string; displayName: string; supportEmail: string; reviewNote: string | null } | null
  products: Product[]; sales: { currency: string; orders: number; gross: string; fees: string; net: string }[]; activeSubscriptions: number
}
type Category = { id: string; name: string }

const DELIVERY = [
  ["access_link", "Access link (sent to the buyer at once)"], ["download", "Download link (sent at once)"],
  ["license_key", "Licence / activation instructions (sent at once)"], ["merchant_api", "My system delivers (API / webhook)"],
  ["manual", "I deliver manually from Orders"],
] as const
const STATUS_HELP: Record<string, string> = {
  draft: "Not visible. Add a price and submit for review.", pending_review: "BukkaPay is reviewing it.",
  published: "Live in the marketplace.", rejected: "Fix what the reviewer asked and submit again.",
  suspended: "Taken down by BukkaPay.", archived: "No longer sold.",
}

export default function MarketplacePage() {
  const { id } = useParams<{ id: string }>()
  const merchant = useMerchant()
  const manage = can(merchant?.role, "settings")
  const { data, error, reload } = useData<Overview>(`/merchants/${id}/marketplace`)
  const { data: cats } = useData<Category[]>(`/merchants/${id}/marketplace/categories`)
  const [msg, setMsg] = useState<{ tone: "error" | "success"; text: string } | null>(null)
  const [apply, setApply] = useState({ displayName: "", supportEmail: "", website: "", about: "", acceptTerms: false })
  const [creating, setCreating] = useState(false)
  const [planFor, setPlanFor] = useState<Product | null>(null)
  const [p, setP] = useState<Record<string, any>>({})
  const [plan, setPlan] = useState<Record<string, any>>({})

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null)
    try { await fn(); setMsg({ tone: "success", text: ok }); reload() } catch (e: any) { setMsg({ tone: "error", text: e.message }) }
  }
  const seller = data?.seller
  const comingSoon = data && data.feature.status !== "available"

  return (
    <>
      <PageHeader title="Marketplace" subtitle="Sell digital products and subscriptions to BukkaPay customers. Sellers and products are reviewed by BukkaPay before they go live; buyers pay from their BukkaPay wallet and you're paid into this business's balance, less BukkaPay's fee."
        actions={<div className="flex gap-2"><Link href={`/m/${id}/marketplace/orders`}><Button variant="secondary">Orders</Button></Link><Link href={`/m/${id}/marketplace/subscribers`}><Button variant="secondary">Subscribers</Button></Link></div>} />
      {msg && <div className="mb-4"><Notice tone={msg.tone}>{msg.text}</Notice></div>}
      {error && <Notice tone="error">{error}</Notice>}
      {comingSoon && <div className="mb-4"><Notice tone="warn">Selling on the marketplace isn't open yet: {data!.feature.message}</Notice></div>}

      {data && (
        <div className="grid gap-4 sm:grid-cols-3 mb-6">
          <Stat label="Seller status" value={<Badge value={seller?.status ?? "not applied"} />} />
          <Stat label="Active subscriptions" value={data.activeSubscriptions} />
          <Stat label="Sales (net to you)" value={data.sales.length ? data.sales.map((s) => money(s.net, s.currency)).join(" · ") : "—"}
            sub={data.sales.map((s) => `${s.orders} orders · ${money(s.gross, s.currency)} gross · ${money(s.fees, s.currency)} BukkaPay fees`).join(" · ")} />
        </div>
      )}

      {data && (!seller || seller.status === "rejected") && manage && !comingSoon && (
        <Card className="mb-6">
          <h2 className="font-semibold mb-1">Apply to sell</h2>
          {data.kybStatus !== "approved" && <div className="mb-3"><Notice tone="warn">Your business verification must be approved before BukkaPay can approve you as a seller. <Link className="underline" href={`/m/${id}/verification`}>Verification</Link></Notice></div>}
          {seller?.reviewNote && <div className="mb-3"><Notice tone="error">Last review: {seller.reviewNote}</Notice></div>}
          <div className="grid sm:grid-cols-2 gap-3">
            <Field label="Store name shown to buyers"><Input value={apply.displayName} onChange={(e) => setApply({ ...apply, displayName: e.target.value })} /></Field>
            <Field label="Support email for buyers"><Input type="email" value={apply.supportEmail} onChange={(e) => setApply({ ...apply, supportEmail: e.target.value })} /></Field>
            <Field label="Website (https://…)"><Input value={apply.website} onChange={(e) => setApply({ ...apply, website: e.target.value })} /></Field>
            <Field label="About your store"><Input value={apply.about} onChange={(e) => setApply({ ...apply, about: e.target.value })} /></Field>
          </div>
          <label className="flex items-center gap-2 text-sm mt-3"><input type="checkbox" checked={apply.acceptTerms} onChange={(e) => setApply({ ...apply, acceptTerms: e.target.checked })} />I accept the BukkaPay marketplace seller terms (only lawful digital products, accurate descriptions, honour my refund policy).</label>
          <Button className="mt-4" disabled={!apply.acceptTerms || !apply.displayName || !apply.supportEmail}
            onClick={() => run(() => api(`/merchants/${id}/marketplace/seller`, { method: "POST", json: { ...apply, website: apply.website || undefined, about: apply.about || undefined } }), "Application sent. BukkaPay will review it.")}>Apply</Button>
        </Card>
      )}
      {seller?.status === "pending" && <div className="mb-6"><Notice tone="info">Your seller application is with BukkaPay for review.</Notice></div>}
      {seller?.status === "suspended" && <div className="mb-6"><Notice tone="error">Your seller account is suspended: {seller.reviewNote}</Notice></div>}

      {seller?.status === "approved" && (
        <>
          <div className="flex items-center justify-between mb-3">
            <h2 className="font-semibold">Products</h2>
            {manage && <Button onClick={() => { setP({ productType: "subscription", currency: merchant?.currency ?? "USD", deliveryMethod: "access_link", refundDays: 14 }); setCreating(true) }}>New product</Button>}
          </div>
          {!data?.products.length ? <Empty>No products yet. Create one, add a price, and submit it for review.</Empty> : (
            <div className="grid gap-4">
              {data.products.map((prod) => (
                <Card key={prod.id}>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2"><h3 className="font-semibold">{prod.name}</h3><Badge value={prod.status} /></div>
                      <p className="text-sm text-ink-muted">{prod.type === "subscription" ? "Subscription" : "One-time"} · {prod.currency} · {STATUS_HELP[prod.status]}</p>
                      {prod.reviewNote && <p className="text-sm text-red-600 mt-1">Reviewer: {prod.reviewNote}</p>}
                    </div>
                    {manage && (
                      <div className="flex gap-2 flex-wrap">
                        {["draft", "rejected", "published", "pending_review"].includes(prod.status) && <Button variant="secondary" onClick={() => { setPlan({ interval: prod.type === "one_time" ? "one_time" : "month", intervalCount: 1, trialDays: 0 }); setPlanFor(prod) }}>Add price</Button>}
                        {["draft", "rejected"].includes(prod.status) && <Button onClick={() => run(() => api(`/merchants/${id}/marketplace/products/${prod.id}/submit`, { method: "POST" }), "Submitted for review.")}>Submit for review</Button>}
                        {prod.status !== "archived" && <Button variant="secondary" onClick={() => run(() => api(`/merchants/${id}/marketplace/products/${prod.id}/archive`, { method: "POST" }), "Archived. Existing subscriptions continue until cancelled.")}>Archive</Button>}
                      </div>
                    )}
                  </div>
                  <div className="mt-3 grid gap-2">
                    {prod.plans.length === 0 ? <p className="text-sm text-ink-muted">No prices yet.</p> : prod.plans.map((pl) => (
                      <div key={pl.id} className="flex items-center justify-between rounded-xl border border-black/5 dark:border-white/10 px-3 py-2 text-sm">
                        <span><b>{pl.name}</b> · {money(pl.price, pl.currency)} {pl.every ?? "one-time"}{pl.trialDays ? ` · ${pl.trialDays}-day trial` : ""}{!pl.active && " · retired"}</span>
                        {manage && pl.active && <button className="text-xs text-ink-muted hover:text-red-600" onClick={() => run(() => api(`/merchants/${id}/marketplace/plans/${pl.id}/deactivate`, { method: "POST" }), "Price retired for new buyers. Existing subscribers keep what they authorised.")}>Retire</button>}
                      </div>
                    ))}
                  </div>
                </Card>
              ))}
            </div>
          )}
        </>
      )}

      <Modal open={creating} title="New product" onClose={() => setCreating(false)}>
        <div className="grid gap-3 max-h-[70vh] overflow-y-auto pr-1">
          <Field label="Name"><Input value={p.name ?? ""} onChange={(e) => setP({ ...p, name: e.target.value })} /></Field>
          <Field label="Tagline"><Input value={p.tagline ?? ""} onChange={(e) => setP({ ...p, tagline: e.target.value })} /></Field>
          <Field label="Description (at least 20 characters)"><textarea className="w-full rounded-xl border border-black/10 bg-transparent p-3 text-sm min-h-24 dark:border-white/10" value={p.description ?? ""} onChange={(e) => setP({ ...p, description: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Category"><Select value={p.categoryId ?? ""} onChange={(e) => setP({ ...p, categoryId: e.target.value })}><option value="">Choose…</option>{(cats ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</Select></Field>
            <Field label="Type"><Select value={p.productType} onChange={(e) => setP({ ...p, productType: e.target.value })}><option value="subscription">Subscription</option><option value="one_time">One-time purchase</option></Select></Field>
          </div>
          <Field label="Currency buyers pay in" hint="Buyers pay from their wallet in this currency."><Select value={p.currency} onChange={(e) => setP({ ...p, currency: e.target.value })}>{Array.from(new Set(["USD", merchant?.currency ?? "ZAR"])).map((c) => <option key={c}>{c}</option>)}</Select></Field>
          <Field label="Delivery"><Select value={p.deliveryMethod} onChange={(e) => setP({ ...p, deliveryMethod: e.target.value })}>{DELIVERY.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
          <Field label="What buyers receive after paying" hint="An https:// link or instructions. Shown only to buyers."><Input value={p.deliveryDetails ?? ""} onChange={(e) => setP({ ...p, deliveryDetails: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Refund window (days)"><Input inputMode="numeric" value={String(p.refundDays ?? 0)} onChange={(e) => setP({ ...p, refundDays: Number(e.target.value) || 0 })} /></Field>
            <Field label="Terms link (https://…)"><Input value={p.termsUrl ?? ""} onChange={(e) => setP({ ...p, termsUrl: e.target.value })} /></Field>
          </div>
          <Field label="Refund policy"><Input value={p.refundPolicy ?? ""} onChange={(e) => setP({ ...p, refundPolicy: e.target.value })} /></Field>
          <Field label="Logo (https://…)"><Input value={p.logoUrl ?? ""} onChange={(e) => setP({ ...p, logoUrl: e.target.value })} /></Field>
          <Button onClick={() => run(async () => { await api(`/merchants/${id}/marketplace/products`, { method: "POST", json: { ...p, termsUrl: p.termsUrl || undefined, logoUrl: p.logoUrl || undefined } }); setCreating(false) }, "Product saved as a draft. Add a price, then submit it.")}>Save draft</Button>
        </div>
      </Modal>

      <Modal open={!!planFor} title={`Add a price · ${planFor?.name ?? ""}`} onClose={() => setPlanFor(null)}>
        <div className="grid gap-3">
          <Field label="Plan name"><Input value={plan.name ?? ""} onChange={(e) => setPlan({ ...plan, name: e.target.value })} placeholder="Standard" /></Field>
          <Field label={`Price (${planFor?.currency})`} hint="Prices can't be edited later: retire a price and add a new one. Subscribers keep the amount they authorised."><Input inputMode="decimal" value={plan.price ?? ""} onChange={(e) => setPlan({ ...plan, price: e.target.value })} /></Field>
          {planFor?.type === "subscription" && <div className="grid grid-cols-3 gap-3">
            <Field label="Every"><Input inputMode="numeric" value={String(plan.intervalCount ?? 1)} onChange={(e) => setPlan({ ...plan, intervalCount: Number(e.target.value) || 1 })} /></Field>
            <Field label="Period"><Select value={plan.interval} onChange={(e) => setPlan({ ...plan, interval: e.target.value })}><option value="week">week(s)</option><option value="month">month(s)</option><option value="year">year(s)</option></Select></Field>
            <Field label="Free trial (days)"><Input inputMode="numeric" value={String(plan.trialDays ?? 0)} onChange={(e) => setPlan({ ...plan, trialDays: Number(e.target.value) || 0 })} /></Field>
          </div>}
          <Field label="Features (comma separated)"><Input value={plan.featuresText ?? ""} onChange={(e) => setPlan({ ...plan, featuresText: e.target.value })} /></Field>
          <Button disabled={!plan.name || !plan.price} onClick={() => run(async () => {
            await api(`/merchants/${id}/marketplace/products/${planFor!.id}/plans`, { method: "POST", json: {
              name: plan.name, price: plan.price, interval: planFor!.type === "one_time" ? "one_time" : plan.interval,
              intervalCount: plan.intervalCount, trialDays: plan.trialDays,
              features: String(plan.featuresText ?? "").split(",").map((s: string) => s.trim()).filter(Boolean) } })
            setPlanFor(null)
          }, planFor?.status === "published" ? "Price added." : "Price added. Submit the product for review when ready.")}>Add price</Button>
        </div>
      </Modal>
      {data && <p className="mt-8 text-xs text-ink-muted">Updated {when(new Date().toISOString())}. Editing a live product's content sends it back to review.</p>}
    </>
  )
}
