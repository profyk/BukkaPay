import type { Metadata } from "next"
import { ContentPage } from "@/components/content"
import { ButtonLink } from "@/components/site"
import { MERCHANT_URL } from "@/lib/site"

export const metadata: Metadata = {
  title: "Developers",
  description: "Integrate BukkaPay checkout, subscriptions, orders and refunds into your website or app with scoped API keys and signed webhooks.",
  alternates: { canonical: "/developers" },
}

const blocks = [
  {
    kind: "features", title: "Build on BukkaPay",
    items: [
      ["Checkout links", "Create a hosted checkout for any amount and share it anywhere."],
      ["Subscription sessions", "Send customers to BukkaPay to review and authorise a plan themselves."],
      ["Orders & delivery", "Read marketplace orders and confirm delivery from your system."],
      ["Refunds", "Refund an order in full; the customer gets their money back at once."],
      ["Subscriptions & invoices", "Read subscribers, invoices and cancel on request."],
      ["Reports", "Pull your transactions into your own accounting."],
      ["POS Connect (coming soon)", "From your POS: create a checkout payment, show its one-time QR, check status, cancel or refund — /api/v1/pos with pos:* scopes."],
    ],
  },
  {
    kind: "features", title: "Secure by design",
    items: [
      ["Scoped keys", "Each key carries only the permissions you give it. Rotate a key without downtime: the old one keeps working for 24 hours."],
      ["Signed webhooks", "Every event is signed (HMAC-SHA256 with a timestamp) so you can verify it came from BukkaPay and reject replays."],
      ["Retries & replay", "Failed deliveries are retried with back-off; you can replay any event, with the same event id, from your dashboard."],
      ["Request logs", "Every API call is logged in your dashboard for 90 days."],
      ["Server-side only", "API keys belong on your server — never in a browser or mobile app."],
      ["Idempotent", "Payments are processed once, even when a request or webhook is retried."],
    ],
  },
  {
    kind: "steps", title: "Get started",
    items: [
      ["Open your business", "Sign up on the merchant dashboard and complete business verification."],
      ["Create a key", "Developers → New key, with just the scopes you need."],
      ["Add a webhook", "Point it at your HTTPS endpoint and send a test event."],
      ["Go live", "Call the API from your server with Authorization: Bearer bkp_…"],
    ],
  },
] as const

export default function Page() {
  return (
    <ContentPage eyebrow="Developers" title="Payments and subscriptions, by API."
      intro="Connect your website or app to BukkaPay: checkout, subscriptions, orders, refunds and reports — with scoped keys and signed webhooks."
      actions={<ButtonLink href={MERCHANT_URL}>Open the merchant dashboard</ButtonLink>}
      blocks={blocks as any} />
  )
}
