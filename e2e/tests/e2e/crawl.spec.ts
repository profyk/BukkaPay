/**
 * Every page, every button: each page of the website, the merchant dashboard (a verified, funded business), the
 * admin console (as an auditor: sees everything, can change nothing) and the pay page is opened and every
 * visible button, tab and internal link on it is clicked (support/crawl.ts). The watchdog fails a page on any
 * uncaught error, console error, broken asset or 5xx. A summary of what was clicked is attached per page.
 */
import { ADMIN, URLS } from "../../env.mjs";
import { createAccount, ok } from "./support/api";
import { clickEverything, type CrawlReport } from "./support/crawl";
import { clearRateLimits } from "./support/redis";
import { test } from "./support/fixtures";
import { fundedMerchant, MERCHANT_TOKEN_KEY } from "./support/merchant";

// Expected answers while clicking blindly: validation (400/409/422), permission (403), not found (404), "code needed" (428).
const EXPECTED_4XX = /status of 4\d\d/;

async function attach(report: CrawlReport) {
  const info = test.info();
  info.annotations.push({ type: "crawl", description: `${report.url}: clicked ${report.clicked.length}, links ${report.links.length}, external ${report.external.length}, skipped ${report.skipped.length}, unclickable ${report.unclickable.length}` });
  await info.attach("crawl.json", { body: JSON.stringify(report, null, 2), contentType: "application/json" });
}

test.describe.configure({ timeout: 10 * 60_000 });

// ─── website ──────────────────────────────────────────────────────────────────
const WEBSITE = ["/", "/about", "/contact", "/contributions", "/countries", "/cross-border", "/delete-account",
  "/developers", "/faq", "/how-it-works", "/legal", "/marketplace", "/merchants", "/partners", "/payment-links",
  "/pricing", "/security", "/subscriptions", "/trade", "/travel", "/wallet"];

test.describe("website: every button", () => {
  for (const path of WEBSITE) {
    test(path, async ({ page, watchdog }) => {
      watchdog.allow(EXPECTED_4XX);
      await attach(await clickEverything(page, URLS.website + path));
    });
  }
});

// ─── merchant dashboard ─────────────────────────────────────────────────────
const MERCHANT_PAGES = ["", "/agent", "/billing", "/customers", "/developers", "/global-payouts", "/bulk-payouts",
  "/insights", "/links", "/marketplace", "/marketplace/orders", "/marketplace/subscribers", "/plan", "/qr",
  "/settings", "/settlements", "/staff", "/support", "/trade", "/transactions", "/verification"];

test.describe("merchant dashboard: every button", () => {
  // Not serial: pages are independent, so one failure doesn't skip the rest (setup re-runs after a worker restart).
  let token = "";
  let mid = "";
  test.beforeAll(async () => {
    const m = await fundedMerchant();
    token = m.owner.token;
    mid = m.mid;
  });
  test.beforeEach(async ({ page }) => {
    await page.addInitScript(([k, t]) => window.localStorage.setItem(k, t), [MERCHANT_TOKEN_KEY, token]);
  });
  test("/businesses", async ({ page, watchdog }) => {
    watchdog.allow(EXPECTED_4XX);
    await attach(await clickEverything(page, `${URLS.merchant}/businesses`));
  });
  for (const sub of MERCHANT_PAGES) {
    test(`/m/[id]${sub || "/"}`, async ({ page, watchdog }) => {
      watchdog.allow(EXPECTED_4XX);
      await attach(await clickEverything(page, `${URLS.merchant}/m/${mid}${sub}`));
    });
  }
});

// ─── admin console ──────────────────────────────────────────────────────────
const ADMIN_PAGES = ["/", "/users", "/transactions", "/kyc", "/audit-logs", "/security", "/wallets", "/cards", "/website",
  "/legal", "/payment-links", "/merchants", "/broadcast", "/approvals", "/ledger", "/reconciliation", "/compliance",
  "/cross-border", "/fees", "/merchant-kyb", "/network/countries", "/network/currencies", "/network/custodians",
  "/network/providers", "/network/corridors", "/international-transfers", "/travel-operators", "/travel-routes",
  "/support-chat", "/enquiries", "/treasury", "/stokvels", "/trade-escrows", "/safeguarding", "/fx-desk", "/revenue",
  "/merchant-plans", "/agents", "/money-controls", "/settlements", "/analytics", "/help-desk", "/sms",
  "/contact-changes", "/features", "/marketplace", "/contributions", "/subscriptions", "/global-payouts", "/developer",
  "/organisation", "/manual"];

test.describe("admin console: every button (auditor)", () => {
  let token = "";
  test.beforeAll(async () => {
    await clearRateLimits();
    token = (await ok<{ token: string }>("POST", "/api/admin/auth/login", { email: ADMIN.auditor, password: ADMIN.password })).token;
  });
  test.beforeEach(async ({ page }) => {
    await page.addInitScript((t) => window.localStorage.setItem("bukkapay_token", t), token);
  });
  for (const path of ADMIN_PAGES) {
    test(path, async ({ page, watchdog }) => {
      watchdog.allow(EXPECTED_4XX);
      await attach(await clickEverything(page, URLS.admin + path));
    });
  }
});

// ─── pay page ───────────────────────────────────────────────────────────────
test.describe("pay page: every button", () => {
  test("payment link (card + wallet options)", async ({ page, watchdog }) => {
    watchdog.allow(EXPECTED_4XX);
    const owner = await createAccount("ZA", { name: "Crawl Payee" });
    const link = await ok<{ id: string }>("POST", "/api/payment-links", { amount: "40.00", description: "Crawl test" }, owner.token);
    await attach(await clickEverything(page, `${URLS.pay}/${link.id}`));
  });
  test("contribution campaign (Paynow options)", async ({ page, watchdog }) => {
    watchdog.allow(EXPECTED_4XX);
    const organiser = await createAccount("ZW", { name: "Crawl Organiser" });
    const c = await ok<{ linkId: string }>("POST", "/api/campaigns", {
      title: "Crawl campaign", campaignType: "church", currency: "USD",
      endDate: new Date(Date.now() + 5 * 86_400_000).toISOString(),
    }, organiser.token);
    await attach(await clickEverything(page, `${URLS.pay}/${c.linkId}`));
  });
});
