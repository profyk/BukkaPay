import type { Metadata } from "next"
import { ContentPage } from "@/components/content"
import { ButtonLink } from "@/components/site"
import { APP_URL, MERCHANT_URL } from "@/lib/site"

export const metadata: Metadata = {
  title: "Subscriptions",
  description: "Subscribe to digital services from your BukkaPay wallet, see every renewal coming, and cancel in one tap.",
  alternates: { canonical: "/subscriptions" },
}

const blocks = [
  {
    kind: "features", title: "Subscriptions you control",
    items: [
      ["Your authorisation, in writing", "Before the first payment you see exactly what will be taken, how often and from which wallet — and you agree to it. Nothing renews without that."],
      ["Every renewal visible", "Next payment date, amount and every invoice in My Subscriptions."],
      ["Reminders", "We remind you before monthly and yearly renewals."],
      ["Cancel in one tap", "No more payments are taken after you cancel; you keep access until the end of the period you paid for."],
      ["No surprise debt", "If a payment fails we tell you and try again for a few days — your wallet is never overdrawn."],
      ["Change plan", "Switch plans from the next renewal, with a new authorisation for the new amount."],
    ],
  },
  {
    kind: "features", title: "For businesses",
    items: [
      ["Plans & trials", "Weekly, monthly or yearly plans with optional free trials for new subscribers."],
      ["Automatic billing", "BukkaPay collects renewals from your customers' wallets and pays your balance, less BukkaPay's fee."],
      ["Subscribers & invoices", "See subscribers, upcoming renewals and failed payments; export reports."],
      ["Webhooks & API", "Hear about every renewal, failure and cancellation in your own systems."],
    ],
  },
] as const

export default function Page() {
  return (
    <ContentPage eyebrow="Subscriptions" title="Every subscription, one place."
      intro="Pay for the digital services you use from your BukkaPay wallet — and stay in control of every renewal."
      actions={<><ButtonLink href={APP_URL}>Open BukkaPay</ButtonLink><ButtonLink href={MERCHANT_URL} variant="secondary">Offer subscriptions</ButtonLink></>}
      blocks={blocks as any} />
  )
}
