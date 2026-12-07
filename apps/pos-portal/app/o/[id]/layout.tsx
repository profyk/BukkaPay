"use client"

import type { ReactNode } from "react"
import { useEffect, useState } from "react"
import { useParams, useRouter } from "next/navigation"
import { OrgShell } from "@/components/portal-shell"
import { api, getToken } from "@/lib/api"
import type { Membership } from "@/lib/hooks"

export default function OrgLayout({ children }: { children: ReactNode }) {
  const { id } = useParams<{ id: string }>()
  const router = useRouter()
  const [name, setName] = useState<string>()
  useEffect(() => {
    if (!getToken()) { router.replace("/login"); return }
    api<Membership[]>("/merchant-memberships").then((ms) => {
      const m = ms.find((x) => x.id === id)
      if (!m) router.replace("/orgs")
      else setName(m.businessName)
    }).catch(() => {})
  }, [id, router])
  return <OrgShell id={id} name={name}>{children}</OrgShell>
}
