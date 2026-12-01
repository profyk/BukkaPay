/**
 * Danger code prompt. The API refuses destructive actions (deletes, blocks,
 * cancellations, publishing…) with 428 `danger_code_required` until the
 * request carries the admin's own danger code and a written reason. The
 * axios interceptor in lib/api.ts calls `askForDangerCode`, which opens the
 * <DangerCodeDialog /> mounted once in App, then retries the same request
 * with the two headers. No page has to know which actions are dangerous:
 * the server decides.
 */

export type DangerPrompt = {
  /** What is being done, e.g. "DELETE /admin/users/…". */
  action: string
  /** Shown above the form, e.g. "Wrong danger code (4 attempt(s) left)." */
  error?: string
  /** The admin has never set a code: send them to the Security page. */
  setupRequired?: boolean
}

export type DangerAnswer = { code: string; reason: string } | null

type Listener = (prompt: DangerPrompt, resolve: (answer: DangerAnswer) => void) => void

let listener: Listener | null = null

export function onDangerPrompt(fn: Listener): () => void {
  listener = fn
  return () => { if (listener === fn) listener = null }
}

export function askForDangerCode(prompt: DangerPrompt): Promise<DangerAnswer> {
  return new Promise((resolve) => {
    if (!listener) return resolve(null)
    listener(prompt, resolve)
  })
}

const ACTION_WORDS: [RegExp, string][] = [
  [/^DELETE /, "Delete"],
  [/\/treasury\/rebalance\/[^/]+\/complete$/, "Confirm USDC sent to Rain"],
  [/\/treasury\/rebalance$/, "Top up Rain collateral"],
  [/\/freeze$/, "Freeze"],
  [/\/block$/, "Block"],
  [/\/cancel$/, "Cancel"],
  [/\/reject$/, "Reject"],
  [/\/revoke$/, "Revoke access"],
  [/\/retire$/, "Retire"],
  [/\/unpublish$/, "Unpublish"],
  [/\/publish$/, "Publish"],
  [/\/fail$/, "Mark as failed"],
  [/\/resolve$/, "Resolve"],
  [/\/decide$/, "Decide approval"],
  [/\/confirm$/, "Confirm payout"],
  [/\/sent$/, "Mark as sent"],
  [/\/settlements\/run$/, "Run settlements"],
  [/\/broadcast$/, "Send broadcast"],
  [/\/kyb$/, "Decide business verification"],
  [/\/status$/, "Change status"],
  [/\/legal-details$/, "Change company details"],
  [/\/adjustments\/controls$/, "Change money controls"],
  [/\/admins\//, "Change admin access"],
]

/** A plain-language name for the request, for the dialog title. */
export function describeAction(method: string, url: string): string {
  const key = `${method.toUpperCase()} ${url.split("?")[0]}`
  const hit = ACTION_WORDS.find(([re]) => re.test(key))
  return hit ? hit[1] : "Confirm this action"
}
