import type { Metadata } from "next"
import Link from "next/link"
import { ThemeToggle } from "@/components/theme-toggle"
import type { ReactNode } from "react"

export const metadata: Metadata = { title: "POS Connect API — BukkaPay POS Developer Portal" }

const TOC = [
  ["overview", "How it works"], ["auth", "Authentication"], ["create", "Create a payment"], ["qr", "Show the QR"],
  ["status", "Payment status"], ["cancel", "Cancel"], ["refunds", "Refunds"], ["webhooks", "Webhooks"],
  ["idempotency", "Idempotency & retries"], ["errors", "Errors"], ["limits", "Limits & currencies"], ["going-live", "Sandbox to production"],
]

function H({ id, children }: { id: string; children: ReactNode }) {
  return <h2 id={id} className="scroll-mt-20 pt-8 font-display text-2xl font-semibold">{children}</h2>
}
function Code({ children }: { children: string }) {
  return <pre className="mt-3 overflow-x-auto rounded-xl bg-[#0D0D1A] p-4 text-xs leading-relaxed text-white"><code>{children}</code></pre>
}
function P({ children }: { children: ReactNode }) { return <p className="mt-3 leading-relaxed text-ink-soft dark:text-white/75">{children}</p> }

export default function Docs() {
  return (
    <div className="mx-auto grid max-w-6xl gap-10 px-4 py-10 lg:grid-cols-[220px_1fr]">
      <nav className="lg:sticky lg:top-6 lg:self-start" aria-label="Contents">
        <div className="flex items-center justify-between gap-2">
          <Link href="/orgs" className="font-display font-semibold">← POS Developer Portal</Link>
          <ThemeToggle />
        </div>
        <ul className="mt-4 space-y-1 text-sm">{TOC.map(([id, t]) => <li key={id}><a className="text-ink-soft hover:underline" href={`#${id}`}>{t}</a></li>)}</ul>
      </nav>
      <article className="min-w-0 pb-24">
        <h1 className="font-display text-4xl font-semibold">POS Connect API</h1>
        <P>Accept BukkaPay wallet payments at your checkout with <b>merchant-presented dynamic QR</b>: your POS creates the payment,
          displays the QR BukkaPay returns, the customer scans it in the BukkaPay app and approves, and BukkaPay confirms to your POS.
          Customer-presented codes are not supported.</P>

        <H id="overview">How it works</H>
        <ol className="mt-3 list-decimal space-y-1 pl-6 text-ink-soft">
          <li>Cashier selects BukkaPay → your POS calls <code>POST /api/v1/pos/transactions</code>.</li>
          <li>Show <code>qrPayload</code> as a QR on your screen or customer display (it expires; default 3 minutes).</li>
          <li>The customer scans, sees your store and the amount, picks a wallet and approves with PIN or biometrics.</li>
          <li>BukkaPay debits the wallet and posts the payment, then sends <code>pos.payment.succeeded</code> to your webhook.</li>
          <li>Verify the webhook (or call the status API), mark the sale paid, print your receipt.</li>
        </ol>
        <P>Statuses: <code>qr_generated</code> → <code>pending_customer</code> (scanned) → <code>successful</code> →
          <code> partially_refunded</code> / <code>refunded</code>; or <code>expired</code>, <code>cancelled</code>.</P>

        <H id="auth">Authentication</H>
        <P>Server-to-server only. Send your API key as a bearer token. Keys are created under Credentials, shown once and stored only
          as a hash. Scopes: <code>pos:write</code> (create, QR, cancel), <code>pos:read</code> (status), <code>pos:refund</code>.
          Test keys work only against the sandbox; live keys work once BukkaPay has approved your integration.</P>
        <Code>{`Authorization: Bearer bkp_<prefix>_<secret>
Idempotency-Key: <unique per request, ≤120 chars>     # required on every POST
Base URL: https://api.bukkapay.com      (sandbox: your sandbox URL)`}</Code>

        <H id="create">Create a payment</H>
        <Code>{`POST /api/v1/pos/transactions
{
  "storeId": "JHB-001",            // your store code, registered under Stores & tills
  "terminalId": "TILL-07",         // your till code
  "merchantReference": "SALE-1001",
  "amount": "149.99",              // string, max 2 decimals (numbers are refused)
  "currency": "ZAR",
  "description": "Groceries",      // optional, shown to the customer
  "basketReference": "BSK-881",    // optional
  "timestamp": "2026-12-08T10:15:00Z"
}

201 Created
{
  "transactionId": "pos_Xb8…",
  "status": "qr_generated",
  "amount": "149.99", "currency": "ZAR",
  "storeId": "JHB-001", "terminalId": "TILL-07", "merchantReference": "SALE-1001",
  "expiresAt": "2026-12-08T10:18:00Z",
  "qrPayload": "bukkapay:pos:v1:pos_Xb8…:3f9a…"
}`}</Code>

        <H id="qr">Show the QR</H>
        <P>Render <code>qrPayload</code> exactly as returned (error correction M or higher). It carries only a signed reference —
          the amount and your details always come from BukkaPay, so the code can&apos;t be edited. If the screen is redrawn, fetch it again:</P>
        <Code>{`POST /api/v1/pos/transactions/{transactionId}/qr      → same transaction, same payload (409 once expired / paid)`}</Code>

        <H id="status">Payment status</H>
        <Code>{`GET /api/v1/pos/transactions/{transactionId}
{ "transactionId": "pos_Xb8…", "status": "successful", "paidAt": "…", "merchantFee": "0.00",
  "netAmount": "149.99", "refundedAmount": "0.00", "settlementReference": "…" }`}</Code>
        <P>Use it when a webhook is late or your POS restarted. A missed webhook never reverses a successful payment.</P>

        <H id="cancel">Cancel</H>
        <Code>{`POST /api/v1/pos/transactions/{transactionId}/cancel     → "cancelled" (only before payment; 409 after — refund instead)`}</Code>

        <H id="refunds">Refunds</H>
        <Code>{`POST /api/v1/pos/refunds
{ "transactionId": "pos_Xb8…", "amount": "50.00", "reason": "Damaged item" }   // omit amount = everything left

201 { "refundId": "posr_…", "status": "successful" | "failed", "amount": "50.00", "failureReason": null }`}</Code>
        <P>Refunds come from your BukkaPay balance back to the customer&apos;s wallet in the checkout currency. Fees aren&apos;t
          returned. If your balance can&apos;t cover it the refund is recorded as <code>failed</code>.</P>

        <H id="webhooks">Webhooks</H>
        <P>Events: <code>pos.payment.pending</code>, <code>pos.payment.succeeded</code>, <code>pos.payment.expired</code>,
          <code> pos.payment.cancelled</code>, <code>pos.payment.failed</code>, <code>pos.refund.succeeded</code>, <code>pos.refund.failed</code>.
          Each POST carries <code>{"{ id, type, data }"}</code> and the header <code>X-BukkaPay-Signature: t=&lt;unix&gt;,v1=&lt;hex&gt;</code>.
          Failed deliveries are retried with back-off; you can replay any delivery (same event id) from Webhooks.</P>
        <Code>{`// Node.js — verify before trusting the event
import crypto from "node:crypto"
function verify(rawBody, header, secret, toleranceSec = 300) {
  const parts = Object.fromEntries(header.split(",").map((p) => p.split("=")))
  const expected = crypto.createHmac("sha256", secret).update(\`\${parts.t}.\${rawBody}\`).digest("hex")
  const fresh = Math.abs(Date.now() / 1000 - Number(parts.t)) <= toleranceSec
  return fresh && crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(parts.v1 ?? ""))
}`}</Code>
        <Code>{`# Python
import hashlib, hmac, time
def verify(raw_body: bytes, header: str, secret: str, tolerance: int = 300) -> bool:
    parts = dict(p.split("=", 1) for p in header.split(","))
    expected = hmac.new(secret.encode(), f"{parts['t']}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return abs(time.time() - int(parts["t"])) <= tolerance and hmac.compare_digest(expected, parts.get("v1", ""))`}</Code>
        <P>Process each event id once (store it), answer 2xx quickly, and do slow work afterwards.</P>

        <H id="idempotency">Idempotency & retries</H>
        <P>Every POST needs an <code>Idempotency-Key</code>. Retrying with the same key and the same body returns the original result
          (the same transaction); the same key with a different body is refused (409/422). A transaction is paid at most once,
          however many times the customer taps Pay.</P>

        <H id="errors">Errors</H>
        <Code>{`{ "error": "human-readable message" }
400  bad request / missing Idempotency-Key      401  invalid or revoked key
403  missing scope, integration not approved or suspended
404  unknown transaction (or another merchant's)  409  wrong state (expired, cancelled, already paid)
422  validation (store/till, currency, limits, amount format)   429  rate limit`}</Code>

        <H id="limits">Limits & currencies</H>
        <P>300 requests per minute per IP. Currencies are those enabled for your integration (by default your settlement currency).
          BukkaPay may set a per-payment and daily limit per integration. Customers can pay from a wallet in another currency; the
          conversion is shown to them before they approve and your POS always receives the checkout amount in your currency.</P>

        <H id="going-live">Sandbox to production</H>
        <ol className="mt-3 list-decimal space-y-1 pl-6 text-ink-soft">
          <li>Build against the sandbox with a test key; use the POS simulator and a sandbox customer account.</li>
          <li>Verify your business (KYB) and request production access from the portal Overview.</li>
          <li>BukkaPay reviews the integration (stores, tills, webhook handling) and activates it.</li>
          <li>Create a live key with the pos:* scopes on your production POS server; rotate keys without downtime.</li>
        </ol>
      </article>
    </div>
  )
}
