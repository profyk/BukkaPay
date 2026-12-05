/**
 * Smoke & navigation: every public page of the website, the merchant entry pages and the pay page's error
 * pages load, render real content and produce no console errors, page errors or broken assets.
 */
import { URLS } from "../../env.mjs";
import { expect, settled, test } from "./support/fixtures";

const WEBSITE = ["/", "/about", "/contact", "/contributions", "/countries", "/cross-border", "/delete-account",
  "/developers", "/faq", "/how-it-works", "/legal", "/marketplace", "/merchants", "/partners", "/payment-links",
  "/pricing", "/security", "/subscriptions", "/trade", "/travel", "/wallet"];

test.describe("website", () => {
  for (const path of WEBSITE) {
    test(`loads ${path}`, async ({ page }) => {
      const res = await page.goto(URLS.website + path);
      expect(res?.status(), "HTTP status").toBeLessThan(400);
      await settled(page);
      await expect(page.locator("h1").first()).toBeVisible();
      await expect(page.locator("body")).not.toContainText(/Application error|Internal Server Error|undefined NaN/);
    });
  }

  test("header navigation reaches other pages", async ({ page }) => {
    await page.goto(URLS.website + "/");
    const links = page.locator("header a[href^='/']");
    const hrefs = [...new Set(await links.evaluateAll((as) => as.map((a) => a.getAttribute("href") || "")))]
      .filter((h) => h && h !== "/").slice(0, 6);
    expect(hrefs.length).toBeGreaterThan(0);
    for (const href of hrefs) {
      const res = await page.goto(URLS.website + href);
      expect(res?.status(), href).toBeLessThan(400);
    }
  });

  test("old paths redirect", async ({ page }) => {
    await page.goto(URLS.website + "/privacy");
    await expect(page).toHaveURL(/\/legal\/privacy-policy$/);
  });
});

test.describe("merchant entry pages", () => {
  test("sign-in page", async ({ page }) => {
    await page.goto(URLS.merchant + "/login");
    await expect(page.getByLabel("Email")).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  });

  test("sign-up page loads the country list from the API", async ({ page }) => {
    await page.goto(URLS.merchant + "/signup");
    await settled(page);
    await expect(page.getByRole("heading", { name: "Create your business account" })).toBeVisible();
    // Countries come from GET /api/public/countries: South Africa must be selectable.
    await expect(page.getByLabel("Country").locator("option", { hasText: "South Africa" })).toHaveCount(1);
  });
});

test.describe("pay page errors", () => {
  test("unknown link shows 'Link not found'", async ({ page, watchdog }) => {
    watchdog.allow(/404/); // the API answers 404 for the unknown link; that's the point of this test
    await page.goto(URLS.pay + "/00000000-0000-4000-8000-000000000000");
    await expect(page.getByRole("heading", { name: "Link not found" })).toBeVisible();
  });

  test("malformed link id is a 404 page", async ({ page, watchdog }) => {
    watchdog.allow(/404/);
    const res = await page.goto(URLS.pay + "/not-a-link");
    expect(res?.status()).toBe(404);
  });
});
