import type { Metadata } from "next"
import { ContentPage } from "@/components/content"
import { ButtonLink } from "@/components/site"
import { APP_URL, MERCHANT_URL } from "@/lib/site"

export const metadata: Metadata = {
  title: "Digital Marketplace",
  description: "Discover and pay for software, AI tools, hosting, courses and digital services from verified sellers — with your BukkaPay wallet.",
  alternates: { canonical: "/marketplace" },
}

const blocks = [
  {
    kind: "features", title: "Everything digital, in one place",
    items: [
      ["AI tools & software", "SaaS, productivity and design tools, developer tools and AI services."],
      ["Hosting & domains", "Website hosting, domains and digital infrastructure."],
      ["Learning", "Online courses and digital education from verified creators."],
      ["Business services", "Digital services for your business, billed the way you choose."],
      ["Downloads", "Digital products delivered to you the moment the payment is confirmed."],
      ["Verified sellers", "Every seller is a verified business, and every product is reviewed by BukkaPay before it is listed."],
    ],
  },
  {
    kind: "steps", title: "How buying works",
    items: [
      ["Choose", "Browse by category or search, compare plans and read the seller's refund policy."],
      ["Review", "See the price, currency, renewal terms and total before you confirm. No hidden fees."],
      ["Pay", "Pay from your BukkaPay wallet in the product's currency, confirmed with your PIN."],
      ["Get access", "Your access link, download or licence appears in My purchases as soon as the payment is confirmed."],
    ],
  },
  {
    kind: "note", title: "Opening in stages",
    body: <>The marketplace opens country by country as sellers are approved. In the BukkaPay mobile apps, buying digital products may be limited by app-store rules; you can always buy on the web at <a className="underline" href={APP_URL}>app.bukkapay.com</a>.</>,
  },
] as const

export default function Page() {
  return (
    <ContentPage eyebrow="Digital Marketplace" title="Powering your digital world."
      intro="Software, AI tools, hosting, courses and digital services from verified sellers — paid from your BukkaPay wallet."
      actions={<><ButtonLink href={APP_URL}>Open BukkaPay</ButtonLink><ButtonLink href={MERCHANT_URL} variant="secondary">Sell on BukkaPay</ButtonLink></>}
      blocks={blocks as any} />
  )
}
