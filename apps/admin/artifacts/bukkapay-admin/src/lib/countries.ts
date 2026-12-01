/** Country name from an ISO code, in the admin's language (falls back to the code). */
const names = typeof Intl !== "undefined" && (Intl as any).DisplayNames
  ? new (Intl as any).DisplayNames(["en"], { type: "region" }) : null

export function countryName(code?: string | null): string {
  if (!code) return "—"
  try { return names?.of(code.toUpperCase()) ?? code } catch { return code }
}

export function flag(code?: string | null): string {
  if (!code || code.length !== 2) return ""
  return String.fromCodePoint(...code.toUpperCase().split("").map((c) => 0x1f1e6 + c.charCodeAt(0) - 65))
}
