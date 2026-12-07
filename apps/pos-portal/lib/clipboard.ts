/** Copy text without ever throwing: the Clipboard API, else the legacy copy command. Returns whether it worked
 *  (browsers can refuse clipboard access; the caller tells the admin so they can copy by hand). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch { /* refused: try the fallback */ }
  try {
    const el = Object.assign(document.createElement("textarea"), { value: text })
    el.setAttribute("readonly", "")
    el.style.position = "fixed"
    el.style.opacity = "0"
    document.body.appendChild(el)
    el.select()
    const ok = document.execCommand("copy")
    document.body.removeChild(el)
    return ok
  } catch {
    return false
  }
}
