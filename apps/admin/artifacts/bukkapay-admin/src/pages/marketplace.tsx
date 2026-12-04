import { useState } from "react"
import { Button } from "@/components/ui/button"
import { DataTable, FormDialog, Page, Pager, Section, Stat, StatusBadge, money, useAction, useApi, when } from "@/components/network/kit"
import { usePermissions } from "@/lib/permissions"

type Overview = {
  customers: number; activeCustomers30d: number; verifiedMerchants: number; marketplaceSellers: number; publishedProducts: number
  pendingReviews: { sellers: number; products: number }; subscriptions: Record<string, number>
  byCurrency: { currency: string; paidOrders: number; grossVolume: string; bukkapayRevenue: string; merchantFunds: string; refunded: string; mrr: string }[]
  notes: string
}
type Seller = { merchantId: string; status: string; displayName: string; supportEmail: string; website: string | null; about: string | null; reviewNote: string | null; businessName: string; kybStatus: string; country: string; appliedAt: string }
type Product = { id: string; name: string; tagline: string | null; description: string; type: string; currency: string; status: string; sellerName: string | null; sellerStatus: string | null; deliveryMethod: string; refundPolicy: string; refundDays: number; termsUrl: string | null; featured: boolean; reviewNote: string | null; plans: { id: string; name: string; price: string; currency: string; every: string | null; trialDays: number; active: boolean }[] }
type Category = { id: string; slug: string; name: string; icon: string | null; sort: number; active: boolean }
type Order = { id: string; reference: string; kind: string; status: string; currency: string; amount: string; fee: string; net: string; product: { name: string | null }; sellerName: string | null; customer: { name: string | null }; createdAt: string; fulfilmentStatus: string }
type Tab = "overview" | "sellers" | "products" | "categories" | "orders" | "refunds" | "reviews"
type RefundReq = { id: string; orderReference: string; amount: string; currency: string; reason: string; status: string; withinPolicy: boolean; sellerName: string | null; orderAmount: string; refundedSoFar: string; createdAt: string }
type Review = { id: string; product: string; customer: string; rating: number; comment: string | null; status: string; createdAt: string }

/** Digital marketplace: ecosystem overview, seller and product moderation, categories, orders.
 *  Approving, rejecting and suspending ask for the danger code and a reason (audited). */
export default function MarketplaceAdminPage() {
  const perms = usePermissions()
  const manage = perms.can("merchants.manage")
  const [tab, setTab] = useState<Tab>("overview")
  const [sellerStatus, setSellerStatus] = useState("pending")
  const [productStatus, setProductStatus] = useState("pending_review")
  const [page, setPage] = useState(1)
  const ov = useApi<Overview>(["eco-overview"], "/admin/ecosystem/overview")
  const sellers = useApi<Seller[]>(["mk-sellers", sellerStatus], "/admin/marketplace/sellers", { status: sellerStatus || undefined })
  const products = useApi<Product[]>(["mk-products", productStatus], "/admin/marketplace/products", { status: productStatus || undefined })
  const cats = useApi<Category[]>(["mk-categories"], "/admin/marketplace/categories")
  const orders = useApi<{ items: Order[]; pages: number; total: number }>(["mk-orders", page], "/admin/marketplace/orders", { page })
  const refunds = useApi<RefundReq[]>(["mk-refunds"], "/admin/marketplace/refund-requests", undefined, { enabled: tab === "refunds" })
  const reviews = useApi<Review[]>(["mk-reviews"], "/admin/marketplace/reviews", undefined, { enabled: tab === "reviews" })
  const [refundDecision, setRefundDecision] = useState<{ r: RefundReq; approve: boolean } | null>(null)
  const act = useAction([["mk-sellers"], ["mk-products"], ["mk-categories"], ["eco-overview"], ["mk-refunds"], ["mk-reviews"]])
  const [deciding, setDeciding] = useState<null | { kind: "seller" | "product"; id: string; name: string; decision: string }>(null)
  const [newCat, setNewCat] = useState(false)
  const o = ov.data

  const decide = (kind: "seller" | "product", id: string, name: string, decision: string) =>
    decision === "approve" ? act.mutate({ url: kind === "seller" ? `/admin/marketplace/sellers/${id}/review` : `/admin/marketplace/products/${id}/review`, body: { decision }, success: "Approved" })
      : setDeciding({ kind, id, name, decision })

  return (
    <Page title="Marketplace" subtitle="Sellers and products go live only after review here. Figures are counted from real orders: gross volume is customers' money, BukkaPay revenue is the fee part only, merchant funds are owed to merchants.">
      <div className="flex gap-2 flex-wrap">
        {(["overview", "sellers", "products", "categories", "orders", "refunds", "reviews"] as Tab[]).map((t) => (
          <Button key={t} size="sm" variant={tab === t ? "default" : "outline"} onClick={() => setTab(t)} className="capitalize">
            {t}{t === "sellers" && o?.pendingReviews.sellers ? ` (${o.pendingReviews.sellers})` : ""}{t === "products" && o?.pendingReviews.products ? ` (${o.pendingReviews.products})` : ""}
          </Button>))}
      </div>

      {tab === "overview" && o && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            <Stat label="Customers" value={o.customers.toLocaleString()} />
            <Stat label="Buyers (30 days)" value={o.activeCustomers30d.toLocaleString()} />
            <Stat label="Verified merchants" value={o.verifiedMerchants.toLocaleString()} />
            <Stat label="Marketplace sellers" value={o.marketplaceSellers.toLocaleString()} />
            <Stat label="Published products" value={o.publishedProducts.toLocaleString()} />
            <Stat label="Waiting for review" value={`${o.pendingReviews.sellers} sellers · ${o.pendingReviews.products} products`} tone={o.pendingReviews.sellers + o.pendingReviews.products ? "warn" : undefined} />
            <Stat label="Active subscriptions" value={`${o.subscriptions.active ?? 0} (+${o.subscriptions.trialing ?? 0} trial)`} />
            <Stat label="Payment failing" value={o.subscriptions.past_due ?? 0} tone={(o.subscriptions.past_due ?? 0) ? "bad" : undefined} />
          </div>
          <Section title="Money by currency">
            <DataTable rows={o.byCurrency} rowKey={(r) => r.currency} empty="No paid orders yet."
              columns={[
                { header: "Currency", cell: (r) => r.currency },
                { header: "Paid orders", className: "text-right", cell: (r) => r.paidOrders },
                { header: "Gross volume", className: "text-right", cell: (r) => money(r.grossVolume, r.currency) },
                { header: "BukkaPay revenue (fees)", className: "text-right", cell: (r) => money(r.bukkapayRevenue, r.currency) },
                { header: "Merchant funds", className: "text-right", cell: (r) => money(r.merchantFunds, r.currency) },
                { header: "Refunded", className: "text-right", cell: (r) => money(r.refunded, r.currency) },
                { header: "MRR", className: "text-right", cell: (r) => money(r.mrr, r.currency) },
              ]} />
            <p className="text-xs text-muted-foreground mt-2">{o.notes}</p>
          </Section>
        </>
      )}

      {tab === "sellers" && (
        <Section title="Seller applications">
          <div className="flex gap-2 mb-3">{["pending", "approved", "rejected", "suspended", ""].map((s) => (
            <Button key={s || "all"} size="sm" variant={sellerStatus === s ? "default" : "outline"} onClick={() => setSellerStatus(s)}>{s || "all"}</Button>))}</div>
          <DataTable rows={sellers.data} loading={sellers.isLoading} rowKey={(s) => s.merchantId} empty="None."
            columns={[
              { header: "Store", cell: (s) => <div><p className="font-semibold">{s.displayName}</p><p className="text-xs text-muted-foreground">{s.businessName} · {s.country} · {s.supportEmail}</p>{s.website && <p className="text-xs">{s.website}</p>}</div> },
              { header: "KYB", cell: (s) => <StatusBadge value={s.kybStatus} /> },
              { header: "Status", cell: (s) => <div><StatusBadge value={s.status} />{s.reviewNote && <p className="text-xs text-muted-foreground">{s.reviewNote}</p>}</div> },
              { header: "Applied", cell: (s) => <span className="text-xs">{when(s.appliedAt)}</span> },
              { header: "", className: "text-right whitespace-nowrap", cell: (s) => manage ? <div className="flex gap-1 justify-end">
                  {s.status !== "approved" && <Button size="sm" disabled={s.kybStatus !== "approved"} title={s.kybStatus !== "approved" ? "Approve KYB first" : undefined} onClick={() => decide("seller", s.merchantId, s.displayName, "approve")}>Approve</Button>}
                  {s.status === "pending" && <Button size="sm" variant="outline" onClick={() => decide("seller", s.merchantId, s.displayName, "reject")}>Reject</Button>}
                  {s.status === "approved" && <Button size="sm" variant="outline" className="text-destructive" onClick={() => decide("seller", s.merchantId, s.displayName, "suspend")}>Suspend</Button>}
                </div> : null },
            ]} />
        </Section>
      )}

      {tab === "products" && (
        <Section title="Products">
          <div className="flex gap-2 mb-3 flex-wrap">{["pending_review", "published", "rejected", "suspended", "draft", ""].map((s) => (
            <Button key={s || "all"} size="sm" variant={productStatus === s ? "default" : "outline"} onClick={() => setProductStatus(s)}>{(s || "all").replace("_", " ")}</Button>))}</div>
          <DataTable rows={products.data} loading={products.isLoading} rowKey={(p) => p.id} empty="None."
            columns={[
              { header: "Product", cell: (p) => <div className="max-w-md"><p className="font-semibold">{p.name}{p.featured && " ★"}</p><p className="text-xs text-muted-foreground">{p.sellerName} ({p.sellerStatus}) · {p.type} · {p.currency} · delivery: {p.deliveryMethod}</p><p className="text-xs line-clamp-3">{p.description}</p><p className="text-xs text-muted-foreground">Refunds: {p.refundPolicy} ({p.refundDays} days){p.termsUrl ? ` · ${p.termsUrl}` : ""}</p></div> },
              { header: "Prices", cell: (p) => <div className="text-xs">{p.plans.map((pl) => <p key={pl.id} className={pl.active ? "" : "line-through text-muted-foreground"}>{pl.name}: {money(pl.price, pl.currency)} {pl.every ?? "one-time"}{pl.trialDays ? ` · ${pl.trialDays}d trial` : ""}</p>)}</div> },
              { header: "Status", cell: (p) => <div><StatusBadge value={p.status} />{p.reviewNote && <p className="text-xs text-muted-foreground">{p.reviewNote}</p>}</div> },
              { header: "", className: "text-right whitespace-nowrap", cell: (p) => manage ? <div className="flex gap-1 justify-end flex-wrap">
                  {p.status === "pending_review" && <Button size="sm" onClick={() => decide("product", p.id, p.name, "approve")}>Publish</Button>}
                  {p.status === "pending_review" && <Button size="sm" variant="outline" onClick={() => decide("product", p.id, p.name, "reject")}>Reject</Button>}
                  {p.status === "published" && <Button size="sm" variant="outline" onClick={() => act.mutate({ url: `/admin/marketplace/products/${p.id}/review`, body: { decision: "feature", featured: !p.featured }, success: p.featured ? "Unfeatured" : "Featured" })}>{p.featured ? "Unfeature" : "Feature"}</Button>}
                  {p.status === "published" && <Button size="sm" variant="outline" className="text-destructive" onClick={() => decide("product", p.id, p.name, "suspend")}>Take down</Button>}
                </div> : null },
            ]} />
        </Section>
      )}

      {tab === "categories" && (
        <Section title="Categories" actions={manage ? <Button size="sm" onClick={() => setNewCat(true)}>New category</Button> : undefined}>
          <DataTable rows={cats.data} loading={cats.isLoading} rowKey={(c) => c.id}
            columns={[
              { header: "Name", cell: (c) => <div><p className="font-semibold">{c.name}</p><p className="text-xs text-muted-foreground font-mono">{c.slug}</p></div> },
              { header: "Order", cell: (c) => c.sort },
              { header: "Status", cell: (c) => <StatusBadge value={c.active ? "active" : "inactive"} /> },
              { header: "", className: "text-right", cell: (c) => manage ? <Button size="sm" variant="outline" onClick={() => act.mutate({ method: "patch", url: `/admin/marketplace/categories/${c.id}`, body: { active: !c.active }, success: c.active ? "Hidden" : "Shown" })}>{c.active ? "Hide" : "Show"}</Button> : null },
            ]} />
        </Section>
      )}

      {tab === "orders" && (
        <Section title="Orders">
          <DataTable rows={orders.data?.items} loading={orders.isLoading} rowKey={(o) => o.id} empty="No orders yet."
            columns={[
              { header: "When", cell: (o) => <span className="text-xs whitespace-nowrap">{when(o.createdAt)}</span> },
              { header: "Order", cell: (o) => <div><p>{o.product.name}</p><p className="text-xs text-muted-foreground">{o.reference} · {o.kind.replace(/_/g, " ")} · {o.sellerName}</p></div> },
              { header: "Customer", cell: (o) => o.customer.name },
              { header: "Amount", className: "text-right", cell: (o) => money(o.amount, o.currency) },
              { header: "Fee", className: "text-right", cell: (o) => money(o.fee, o.currency) },
              { header: "Status", cell: (o) => <div className="flex gap-1"><StatusBadge value={o.status} /><StatusBadge value={o.fulfilmentStatus} /></div> },
            ]} />
          {orders.data && orders.data.pages > 1 && <Pager page={page} pages={orders.data.pages} total={orders.data.total} onPage={setPage} />}
        </Section>
      )}

      {tab === "refunds" && (
        <Section title="Escalated refund requests (the merchant didn't answer in 5 days)">
          <DataTable rows={refunds.data} loading={refunds.isLoading} rowKey={(r) => r.id} empty="None waiting."
            columns={[
              { header: "Asked", cell: (r) => <span className="text-xs">{when(r.createdAt)}</span> },
              { header: "Order", cell: (r) => <div><p className="font-mono text-xs">{r.orderReference}</p><p className="text-xs text-muted-foreground">{r.sellerName} · paid {money(r.orderAmount, r.currency)} · refunded {money(r.refundedSoFar, r.currency)}</p></div> },
              { header: "Asks", cell: (r) => <div><p>{money(r.amount, r.currency)}</p><p className="text-xs text-muted-foreground">{r.withinPolicy ? "within the refund window" : "outside the refund window"}</p></div> },
              { header: "Reason", cell: (r) => <span className="text-sm">{r.reason}</span> },
              { header: "", className: "text-right whitespace-nowrap", cell: (r) => perms.can("support.manage") ? <div className="flex gap-1 justify-end">
                  <Button size="sm" onClick={() => setRefundDecision({ r, approve: true })}>Refund</Button>
                  <Button size="sm" variant="outline" onClick={() => setRefundDecision({ r, approve: false })}>Decline</Button></div> : null },
            ]} />
        </Section>
      )}
      {tab === "reviews" && (
        <Section title="Reviews">
          <DataTable rows={reviews.data} loading={reviews.isLoading} rowKey={(r) => r.id} empty="No reviews yet."
            columns={[
              { header: "When", cell: (r) => <span className="text-xs">{when(r.createdAt)}</span> },
              { header: "Product", cell: (r) => r.product },
              { header: "Review", cell: (r) => <div><p>{"★".repeat(r.rating)}{"☆".repeat(5 - r.rating)} · {r.customer}</p><p className="text-sm text-muted-foreground">{r.comment}</p></div> },
              { header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
              { header: "", className: "text-right", cell: (r) => manage ? <Button size="sm" variant="outline" onClick={() => act.mutate({ url: `/admin/marketplace/reviews/${r.id}/status`, body: { status: r.status === "visible" ? "hidden" : "visible" }, success: r.status === "visible" ? "Hidden" : "Shown" })}>{r.status === "visible" ? "Hide" : "Show"}</Button> : null },
            ]} />
        </Section>
      )}
      {refundDecision && <FormDialog open={!!refundDecision} onOpenChange={(o) => !o && setRefundDecision(null)}
        title={`${refundDecision.approve ? "Refund" : "Decline"} ${refundDecision.r.orderReference}`}
        description={refundDecision.approve ? "The money comes from the merchant's balance back to the customer. You'll be asked for your danger code." : "The customer sees your reason."}
        fields={[...(refundDecision.approve ? [{ name: "amount", label: `Amount (up to ${refundDecision.r.amount})`, type: "number" as const }] : []),
          { name: "response", label: "Reason (shown to the customer and merchant)", type: "textarea" as const, required: true }]}
        initial={{ amount: refundDecision.r.amount }}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: `/admin/marketplace/refund-requests/${refundDecision.r.id}/decide`,
          body: { approve: refundDecision.approve, response: v.response, amount: v.amount ? String(v.amount) : undefined }, success: "Done" }).then(() => setRefundDecision(null)).catch(() => {})} />}
      {deciding && (
        <FormDialog open={!!deciding} onOpenChange={(v) => !v && setDeciding(null)}
          title={`${deciding.decision === "reject" ? "Reject" : deciding.decision === "suspend" ? (deciding.kind === "seller" ? "Suspend" : "Take down") : deciding.decision} · ${deciding.name}`}
          description={deciding.kind === "seller" && deciding.decision === "suspend" ? "All their products leave the store at once; existing subscriptions keep their terms." : "The merchant sees your note."}
          fields={[{ name: "note", label: "Reason (shown to the merchant)", type: "textarea", required: true }]}
          busy={act.isPending}
          onSubmit={(v) => act.mutateAsync({ url: deciding.kind === "seller" ? `/admin/marketplace/sellers/${deciding.id}/review` : `/admin/marketplace/products/${deciding.id}/review`,
            body: { decision: deciding.decision, note: v.note }, success: "Done" }).then(() => setDeciding(null)).catch(() => {})} />
      )}
      <FormDialog open={newCat} onOpenChange={setNewCat} title="New category"
        fields={[{ name: "name", label: "Name", required: true }, { name: "icon", label: "Icon (Ionicons name)", placeholder: "apps-outline" }, { name: "sort", label: "Order", type: "number" }]}
        busy={act.isPending}
        onSubmit={(v) => act.mutateAsync({ url: "/admin/marketplace/categories", body: { name: v.name, icon: v.icon || undefined, sort: v.sort ? Number(v.sort) : undefined }, success: "Category added" }).catch(() => {})} />
    </Page>
  )
}
