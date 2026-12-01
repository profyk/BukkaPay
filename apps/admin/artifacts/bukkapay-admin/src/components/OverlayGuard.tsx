import { useEffect } from "react"

/**
 * Radix popups (dialogs, sheets, menus) lock the page with `pointer-events: none`
 * and a scroll lock on <body>. When one popup opens from another (a confirm
 * from a dropdown, the danger-code prompt over a form), the lock can outlive
 * them all and the page stays dimmed / unclickable. Once no popup is open,
 * this lifts any leftover lock.
 */
export function OverlayGuard() {
  useEffect(() => {
    const anyOpen = () =>
      document.querySelector('[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"], [role="menu"][data-state="open"]')
    const lift = () => {
      if (anyOpen()) return
      if (document.body.style.pointerEvents === "none") document.body.style.pointerEvents = ""
      document.querySelectorAll("[data-radix-portal], [data-radix-popper-content-wrapper]").forEach((el) => {
        if (!el.querySelector('[data-state="open"]') && !el.childElementCount) el.remove()
      })
    }
    let t: ReturnType<typeof setTimeout> | undefined
    const obs = new MutationObserver(() => { clearTimeout(t); t = setTimeout(lift, 250) })
    obs.observe(document.body, { attributes: true, attributeFilter: ["style"], childList: true, subtree: false })
    return () => { obs.disconnect(); clearTimeout(t) }
  }, [])
  return null
}
