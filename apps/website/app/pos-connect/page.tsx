import type { Metadata } from "next"
import { ContentPage } from "@/components/content"
import { Badge, ButtonLink } from "@/components/site"
import { MERCHANT_URL } from "@/lib/site"

export const metadata: Metadata = {
  title: "POS Connect — pay at the till with BukkaPay",
  description: "Let customers pay at your existing checkout from their BukkaPay wallet: your POS shows a one-time QR, the customer scans and approves, your till is told in seconds.",
  alternates: { canonical: "/pos-connect" },
}

const blocks = [
  {
    kind: "steps", eyebrow: "How it works", title: "Your wallet. Every checkout.",
    items: [
      ["The cashier chooses BukkaPay", "Your POS asks BukkaPay for a payment for the exact amount at that till."],
      ["Your screen shows a one-time QR", "Created for this sale only, it expires in minutes and can't be edited or reused."],
      ["The customer scans and approves", "In the BukkaPay app they see your store, the amount and exactly what leaves their wallet, then confirm with PIN, Face ID or fingerprint."],
      ["Your till is told", "BukkaPay confirms to your POS with a signed message (and a status check), and you print your normal receipt."],
    ],
  },
  {
    kind: "features", title: "Built for busy tills",
    items: [
      ["Works with your POS", "One API for your existing checkout. No new hardware: the QR shows on the screen you already have."],
      ["Stores and tills", "Register each store and till with the codes your POS already uses; see every payment per store and till."],
      ["Paid once, never twice", "Repeated requests and double taps are recognised — a sale is paid at most once."],
      ["Refunds at the counter", "Full or partial refunds straight back to the customer's wallet, from the dashboard or your POS."],
      ["Clear money trail", "Every payment is one balanced entry on BukkaPay's ledger, with a daily settlement report: gross, fees, refunds and net."],
      ["Any wallet", "Customers can pay from their local or USD wallet; any conversion and fee is shown before they approve."],
    ],
  },
  {
    kind: "features", title: "Secure by design",
    items: [
      ["One-time codes", "The QR holds only a signed reference: the amount and your details always come from BukkaPay, never from the code."],
      ["Strong customer approval", "Every payment is approved with the customer's PIN or device biometrics."],
      ["Signed confirmations", "Webhooks are signed (HMAC-SHA256 with a timestamp), retried with back-off and can be replayed."],
      ["Scoped keys", "Your POS uses keys that can only create, read or refund POS payments — rotate them without downtime."],
    ],
  },
  {
    kind: "note", title: "Availability",
    body: <>POS Connect <Badge>Coming soon</Badge> is opening to verified businesses. Apply from the merchant dashboard (POS Connect) after
      business verification; BukkaPay reviews each integration before live payments, and you can test with sandbox keys first.
      BukkaPay doesn&apos;t yet have a live retail partner, and we&apos;ll only name retailers once they accept BukkaPay.</>,
  },
] as const

export default function Page() {
  return (
    <ContentPage eyebrow="POS Connect" title="Accept BukkaPay at your tills."
      intro="Customers pay at your existing checkout from their BukkaPay wallet — no card needed. Your POS shows a one-time QR; they scan it with the BukkaPay app and approve."
      actions={<><ButtonLink href={MERCHANT_URL}>Apply in the merchant dashboard</ButtonLink><ButtonLink href="/developers" variant="secondary">For POS developers</ButtonLink></>}
      blocks={blocks as any} />
  )
}
