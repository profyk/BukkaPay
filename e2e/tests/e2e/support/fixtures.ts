/**
 * `test` with a page watchdog: every test fails on an uncaught page error, a console error, or a failed
 * same-origin asset/API request, unless that test explicitly expects it (`watchdog.allow(/pattern/)`).
 */
import { test as base, expect, type Page } from "@playwright/test";

import { clearRateLimits } from "./redis";

type Watchdog = { problems: string[]; allow: (re: RegExp) => void };

export const test = base.extend<{ watchdog: Watchdog }>({
  watchdog: [async ({ page }, use) => {
    await clearRateLimits();  // E2E traffic is all from 127.0.0.1: start every test with fresh per-IP counters
    const problems: string[] = [];
    const allowed: RegExp[] = [];
    const record = (msg: string) => { if (!allowed.some((re) => re.test(msg))) problems.push(msg); };
    page.on("pageerror", (e) => record(`pageerror: ${e.message}`));
    page.on("console", (m) => { if (m.type() === "error") record(`console: ${m.text()}`); });
    page.on("response", (r) => {
      const u = new URL(r.url());
      const ours = ["localhost", "127.0.0.1"].includes(u.hostname);
      if (ours && r.status() >= 500) record(`HTTP ${r.status()} ${r.request().method()} ${u.pathname}`);
      if (ours && r.status() === 404 && /\/_next\/|\.(js|css|png|svg|woff2?)$/.test(u.pathname)) {
        record(`missing asset ${u.pathname}`);
      }
    });
    page.on("requestfailed", (r) => {
      const u = new URL(r.url());
      if (["localhost", "127.0.0.1"].includes(u.hostname) && r.failure()?.errorText !== "net::ERR_ABORTED") {
        record(`request failed ${u.pathname}: ${r.failure()?.errorText}`);
      }
    });
    await use({ problems, allow: (re) => allowed.push(re) });
    expect(problems, "page errors / console errors / broken requests").toEqual([]);
  }, { auto: true }],
});

export { expect };

/** Wait until the page has no network activity left (data loaded). */
export const settled = (page: Page) => page.waitForLoadState("networkidle");
