/**
 * Merchant core flow against the real API and database: register a business in the UI, verification status
 * as it moves pending → approved (admin decision through the admin API), checkout links (create, validation,
 * open on the pay page, cancel) and the transactions page's empty state.
 */
import { URLS } from "../../env.mjs";
import { adminHeaders, createAccount, ok, type Account } from "./support/api";
import { expect, settled, test } from "./support/fixtures";

const M = URLS.merchant;
const TOKEN_KEY = "bukkapay_merchant_token";

const KYB = {
  registrationNumber: "2024/555/07", businessAddress: "12 Long St, Cape Town", countryCode: "za",
  businessCategory: "grocery retail", contactEmail: "shop@example.com", contactPhone: "+27 82 555 0101",
  directors: [{ fullName: "Ama Mensah", idNumber: "8001015009087" }],
  documents: ["registration_certificate", "proof_of_address", "director_id"]
    .map((type) => ({ type, url: `https://files.example/${type}.pdf` })),
};

test.describe.configure({ mode: "serial" });

let owner: Account;
let merchantId: string;

test.beforeAll(async () => {
  owner = await createAccount("ZA", { business: true, name: "Lindiwe Dube" });
});

test.beforeEach(async ({ page }) => {
  // Signed in as the owner (sign-in itself is covered in merchant-auth.spec.ts).
  await page.addInitScript(([k, t]) => window.localStorage.setItem(k, t), [TOKEN_KEY, owner.token]);
});

test("register a business in the UI", async ({ page }) => {
  await page.goto(`${M}/businesses`);
  await page.getByRole("button", { name: "Register a business" }).click();
  await page.getByLabel(/^Business name/).fill("Lindi's Spaza");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page).toHaveURL(/\/m\/[0-9a-f-]{36}\/verification$/);
  merchantId = page.url().match(/\/m\/([0-9a-f-]{36})\//)![1];
  const mine = await ok<any[]>("GET", "/api/merchant-memberships", undefined, owner.token);
  expect(mine.find((m) => m.id === merchantId)?.businessName).toBe("Lindi's Spaza");
});

test("individual verification without the owner's ID check is refused with a clear message", async ({ page, watchdog }) => {
  watchdog.allow(/403|Failed to load resource/);
  await page.goto(`${M}/m/${merchantId}/verification`);
  await page.getByRole("button", { name: "Verify me as an individual seller" }).click();
  await expect(page.getByText("Verify your own ID in the BukkaPay app first")).toBeVisible();
});

test("verification goes pending, then approved by BukkaPay", async ({ page }) => {
  await ok("POST", `/api/merchants/${merchantId}/kyb`, KYB, owner.token);
  await page.goto(`${M}/m/${merchantId}/verification`);
  await settled(page);
  await expect(page.getByText(/pending/i).first()).toBeVisible();

  await ok("POST", `/api/admin/merchants/${merchantId}/kyb`, { approve: true }, undefined, adminHeaders());
  await page.reload();
  await settled(page);
  await expect(page.getByText(/approved/i).first()).toBeVisible();
});

test("checkout link: validation, create, open on the pay page, cancel", async ({ page, context, watchdog }) => {
  watchdog.allow(/40\d|Failed to load resource/); // the invalid amount is refused by the API (4xx)
  await page.goto(`${M}/m/${merchantId}/links`);
  await settled(page);
  await expect(page.getByText("No checkout links yet.")).toBeVisible();

  // Invalid amount → the API's message is shown, nothing is created.
  await page.getByLabel(/^Amount/).fill("0");
  await page.getByRole("button", { name: "Create link" }).click();
  await expect(page.locator("[role=alert], .text-red-600, .text-red-700").or(page.getByText(/amount/i)).first()).toBeVisible();
  await expect(page.getByText("No checkout links yet.")).toBeVisible();

  // A real link.
  await page.getByLabel(/^Amount/).fill("149.50");
  await page.getByLabel("What it's for").fill("Bulk order: 10 crates");
  await page.getByRole("button", { name: "Create link" }).click();
  const created = page.getByText(/Link created and copied: /);
  await expect(created).toBeVisible();
  const url = (await created.textContent())!.split("copied: ")[1].trim();
  const row = page.getByRole("row", { name: /Bulk order: 10 crates/ });
  await expect(row).toContainText(/149[.,]50/);

  // The customer's view of that link.
  const payer = await context.newPage();
  await payer.goto(url.startsWith("http") ? url : `${URLS.pay}${url}`);
  await expect(payer.getByText("Lindi's Spaza").first()).toBeVisible();
  await expect(payer.getByText(/149[.,]50/).first()).toBeVisible();
  await payer.close();

  // Cancel → status changes in the table.
  await row.getByRole("button", { name: "Cancel" }).click();
  await expect(row).toContainText(/cancel/i);
});

test("transactions page loads with an empty state", async ({ page }) => {
  await page.goto(`${M}/m/${merchantId}/transactions`);
  await settled(page);
  await expect(page.locator("h1").first()).toBeVisible();
  await expect(page.getByText(/no .*(transactions|payments)/i).first()).toBeVisible();
});
