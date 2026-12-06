/**
 * "Click everything": open a page, then click every visible button, tab and internal link on it, one at a time,
 * returning to the page after any navigation and closing any dialog a click opens. The page watchdog (fixtures.ts)
 * fails the test on any uncaught page error, console error (other than expected 4xx answers) or 5xx.
 *
 * Skipped on purpose (they have dedicated tests or must never be fired blindly): sign-out, delete, account
 * closure, print. External links are checked for a real href instead of being followed.
 */
import { expect, type Page } from "@playwright/test";

const SELECTOR = "button, a[href], [role=tab], [role=menuitem], summary";
const SKIP = /sign ?out|log ?out|delete|close (my )?account|deactivate|print|remove device/i;

export type CrawlReport = { url: string; clicked: string[]; links: string[]; skipped: string[]; external: string[];
  unclickable: string[] };

// Internal links are checked once per target across the run (the same header/footer links appear on every page):
// the target must answer < 400. Buttons, tabs and menus are always clicked, because they run page logic.
const checkedLinks = new Set<string>();

async function ready(page: Page) {
  await page.waitForLoadState("load");
  await expect(page.locator("h1, h2").first()).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(400);
}

async function closeOverlays(page: Page) {
  for (let i = 0; i < 3; i++) {
    const open = page.locator("[role=dialog]:visible, [role=alertdialog]:visible");
    if (!(await open.count())) return;
    await page.keyboard.press("Escape");
    await page.waitForTimeout(200);
  }
}

export async function clickEverything(page: Page, url: string, { max = 120 }: { max?: number } = {}): Promise<CrawlReport> {
  const report: CrawlReport = { url, clicked: [], links: [], skipped: [], external: [], unclickable: [] };
  const origin = new URL(url).origin;
  page.context().on("page", (p) => { if (p !== page) p.close().catch(() => undefined); }); // popups / new tabs
  await page.goto(url, { timeout: 60_000 });
  await ready(page);
  const total = Math.min(await page.locator(SELECTOR).count(), max);
  for (let i = 0; i < total; i++) {
    if (page.url().split("#")[0] !== url.split("#")[0]) { await page.goto(url, { timeout: 60_000 }); await ready(page); }
    await closeOverlays(page);
    const el = page.locator(SELECTOR).nth(i);
    if (!(await el.isVisible().catch(() => false))) continue;
    const label = ((await el.getAttribute("aria-label").catch(() => null))
      || (await el.innerText({ timeout: 2000 }).catch(() => "")) || "").replace(/\s+/g, " ").trim().slice(0, 60) || `#${i}`;
    if (SKIP.test(label)) { report.skipped.push(label); continue; }
    const href = await el.getAttribute("href").catch(() => null);
    const target = await el.getAttribute("target").catch(() => null);
    if (href !== null) {
      expect(href.trim(), `link "${label}" on ${url} has an empty href`).not.toBe("");
      expect(href, `link "${label}" on ${url} is a dead "#" link`).not.toBe("#");
      const abs = new URL(href, url);
      if (abs.origin !== origin || target === "_blank" || /^(mailto|tel|https?:\/\/wa\.me)/.test(href)) {
        report.external.push(`${label} → ${href}`);
        continue;
      }
      const key = abs.origin + abs.pathname;
      if (!checkedLinks.has(key)) {
        let res;
        for (let attempt = 1; ; attempt++) {  // a dropped connection under load is retried, a bad status is not
          try { res = await page.request.get(abs.toString(), { maxRedirects: 5, timeout: 60_000 }); break; }
          catch (e) { if (attempt === 3) throw e; await page.waitForTimeout(2000); }
        }
        expect(res.status(), `link "${label}" on ${url} → ${abs.pathname}`).toBeLessThan(400);
        checkedLinks.add(key);
      }
      report.links.push(`${label} → ${abs.pathname}`);
      continue;
    }
    if (await el.isDisabled().catch(() => false)) continue;
    try {
      await el.click({ timeout: 5000 });
      report.clicked.push(label);
    } catch {
      report.unclickable.push(label);
      continue;
    }
    await page.waitForTimeout(350);
    await closeOverlays(page);
  }
  return report;
}
