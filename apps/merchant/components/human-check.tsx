"use client"

/** Shows Cloudflare's security check only when needed (most people never see it). Put it inside sign-in forms. */
import { useEffect, useRef } from "react"
import { TURNSTILE_SITE_KEY, humanCheckEnabled, loadTurnstile, setHumanToken, setWidget } from "@/lib/turnstile"

export function HumanCheck() {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    let id: string | null = null
    let cancelled = false
    if (!humanCheckEnabled()) return
    loadTurnstile().then(() => {
      if (cancelled || !box.current || !window.turnstile) return
      id = window.turnstile.render(box.current, {
        sitekey: TURNSTILE_SITE_KEY, appearance: "interaction-only", theme: "auto", action: "sign-in",
        callback: (t: string) => setHumanToken(t),
        "expired-callback": () => setHumanToken(null),
        "error-callback": () => setHumanToken(null),
      })
      setWidget(id)
    }).catch(() => { /* blocked or offline: the server decides */ })
    return () => { cancelled = true; if (id) window.turnstile?.remove(id); setWidget(null); setHumanToken(null) }
  }, [])
  return <div ref={box} className="flex justify-center empty:hidden" />
}
