"use client"

import { useState } from "react"
import { copyText } from "@/lib/clipboard"
import { Button } from "@/components/ui"

/** A Copy button that always answers: "Copied" or "Couldn't copy" (browsers may block clipboard access). */
export function CopyButton({ text, label = "Copy", variant = "ghost" }: { text: string; label?: string; variant?: "ghost" | "secondary" | "primary" }) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle")
  return (
    <Button variant={variant} onClick={async () => {
      setState((await copyText(text)) ? "ok" : "fail")
      setTimeout(() => setState("idle"), 2500)
    }}>{state === "ok" ? "Copied" : state === "fail" ? "Couldn't copy" : label}</Button>
  )
}
