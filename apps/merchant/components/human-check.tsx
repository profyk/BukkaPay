"use client"

/** Shows Cloudflare's security check only when needed (most people never see it). Put it inside sign-in forms. */
import { useEffect, useRef, useState } from "react"
import { TURNSTILE_SITE_KEY, humanCheckEnabled, loadTurnstile, setHumanToken, setWidget } from "@/lib/turnstile"

export function HumanCheck() {
  const box = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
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
        "error-callback": () => { setHumanToken(null); setFailed(true) },
      })
      setWidget(id)
    }).catch(() => setFailed(true))  // blocked (ad blocker, network filter) or offline
    return () => { cancelled = true; if (id) window.turnstile?.remove(id); setWidget(null); setHumanToken(null) }
  }, [attempt])
  return (
    <>
      <div ref={box} className="flex justify-center empty:hidden" />
      {failed && (
        <p role="alert" className="text-center text-xs text-amber-700 dark:text-amber-300">
          The security check couldn&apos;t load. Turn off any ad or tracker blocker for this site, or try another network.{" "}
          <button type="button" className="font-semibold underline" onClick={() => { setFailed(false); setAttempt((n) => n + 1) }}>Try again</button>
        </p>
      )}
    </>
  )
}
