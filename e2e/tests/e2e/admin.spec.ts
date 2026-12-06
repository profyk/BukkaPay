/**
 * Admin console (admin.bukkapay.com) end to end against the real API: sign-in with MFA (TOTP), session,
 * sign-out; role-based access (customer support can't reach finance pages, and the API refuses too);
 * business verification (reject needs a reason, approve unlocks the merchant); a dangerous action that needs
 * the admin's danger code and a reason (suspending a contribution campaign, visible on the public pay page);
 * and every console page loading without errors for an auditor (view-everything role).
 * Admins are seeded by backend/scripts/e2e_server.py with TEST credentials (e2e/env.mjs → ADMIN).
 */
import type { Page } from "@playwright/test";

import { ADMIN, URLS } from "../../env.mjs";
import { api, createAccount, ok } from "./support/api";
import { expect, settled, test } from "./support/fixtures";
import { totp } from "./support/totp";

const A = URLS.admin;

async function signIn(page: Page, email: string, { mfa = false, code }: { mfa?: boolean; code?: string } = {}) {
  await page.goto(`${A}/login`);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(ADMIN.password);
  await page.getByRole("button", { name: "Continue" }).click();
  if (mfa) {
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByText("Enter your authenticator code")).toBeVisible({ timeout: 30_000 });
    // The field submits by itself on the sixth digit.
    await dialog.getByLabel("Authenticator code").fill(code ?? totp(ADMIN.totpSecret));
  }
}

/** Answer the console's danger-code dialog (opened when the API asks for the code: 428). */
async function confirmDanger(page: Page, code: string, reason = "E2E check: verified against the ticket") {
  const danger = page.getByRole("dialog", { name: /— danger code$/ });
  await expect(danger).toBeVisible({ timeout: 30_000 });
  await danger.getByLabel("Reason", { exact: true }).fill(reason);
  await danger.getByLabel("Danger code").fill(code);
  await danger.getByRole("button", { name: "Confirm" }).click();
}

test.describe.configure({ timeout: 180_000 });

const adminToken = (page: Page) => page.evaluate(() => {
  for (const k of Object.keys(localStorage)) if (/token/i.test(k)) return localStorage.getItem(k);
  return null;
});

test("sign-in needs the password and the authenticator code; session persists; sign-out", async ({ page, watchdog }) => {
  watchdog.allow(/status of 40[13]|status of 428/); // wrong password / wrong code / "code needed" are expected here
  // Wrong password.
  await page.goto(`${A}/login`);
  await page.getByLabel("Work email").fill(ADMIN.compliance);
  await page.getByLabel("Password", { exact: true }).fill("wrong-password-1");
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByText(/Invalid email or password/)).toBeVisible({ timeout: 30_000 });

  // Right password → MFA step; a wrong code is refused, the right one signs in.
  await signIn(page, ADMIN.compliance, { mfa: true, code: "000000" });
  await expect(page.getByText(/authenticator code is wrong or expired/)).toBeVisible();
  await page.getByRole("dialog").getByLabel("Authenticator code").fill(totp(ADMIN.totpSecret));
  await expect(page).not.toHaveURL(/\/login/, { timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible();

  await page.getByRole("button", { name: "Sign Out" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Sign Out" }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.goto(`${A}/fees`);
  await expect(page).toHaveURL(/\/login/);
});

test("customer support only sees what its role allows, and the API agrees", async ({ page, watchdog }) => {
  watchdog.allow(/status of 403/);
  await signIn(page, ADMIN.support);
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible({ timeout: 30_000 });
  // Sidebar follows the role's permissions: no fees (fees.view), ledger (ledger.view) or admin management
  // (admins.manage); transactions it may view, so Global Payouts (transactions.view) is there.
  await expect(page.getByRole("link", { name: "Fees & Limits" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Ledger", exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Admins & Roles" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Global Payouts" }).first()).toBeVisible();
  const token = await adminToken(page);
  expect(token).toBeTruthy();
  // Support can't change fees or decide business verification, whatever the browser shows.
  const fees = await api("GET", "/api/admin/network/fees", undefined, token!);
  expect(fees.status).toBe(403);
  const kyb = await api("POST", "/api/admin/merchants/00000000-0000-4000-8000-000000000000/kyb", { approve: true }, token!);
  expect(kyb.status).toBe(403);
});

test("business verification: rejecting needs a reason; approving unlocks the merchant", async ({ page, watchdog }) => {
  watchdog.allow(/status of 4(03|28)/);
  const kyb = (name: string) => ({
    registrationNumber: "2024/555/07", businessAddress: "12 Long St, Cape Town", countryCode: "za",
    businessCategory: "grocery retail", contactEmail: "shop@example.com", contactPhone: "+27 82 555 0101",
    directors: [{ fullName: name, idNumber: "8001015009087" }],
    documents: ["registration_certificate", "proof_of_address", "director_id"].map((type) => ({ type, url: `https://files.example/${type}.pdf` })),
  });
  const owner1 = await createAccount("ZA", { business: true });
  const owner2 = await createAccount("ZA", { business: true });
  const m1 = (await ok<{ id: string }>("POST", "/api/merchants", { businessName: "Reject Me Traders", businessType: "retail" }, owner1.token)).id;
  const m2 = (await ok<{ id: string }>("POST", "/api/merchants", { businessName: "Approve Me Foods", businessType: "retail" }, owner2.token)).id;
  await ok("POST", `/api/merchants/${m1}/kyb`, kyb("Ama Mensah"), owner1.token);
  await ok("POST", `/api/merchants/${m2}/kyb`, kyb("Kofi Boateng"), owner2.token);

  await signIn(page, ADMIN.compliance, { mfa: true });
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible({ timeout: 30_000 });
  await page.goto(`${A}/merchant-kyb`);
  await settled(page);

  const row1 = page.getByRole("row", { name: /Reject Me Traders/ });
  await row1.getByRole("button", { name: "Reject" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("button", { name: "Reject" })).toBeDisabled(); // a reason is required
  await dialog.getByLabel("Reason (shown to the merchant)").fill("Registration number doesn't match the certificate");
  await dialog.getByRole("button", { name: "Reject" }).click();
  await confirmDanger(page, ADMIN.dangerCode);  // verification decisions need the danger code
  await expect(page.getByRole("row", { name: /Reject Me Traders/ })).toHaveCount(0, { timeout: 30_000 });

  await page.getByRole("row", { name: /Approve Me Foods/ }).getByRole("button", { name: "Approve" }).click();
  await confirmDanger(page, ADMIN.dangerCode);
  await expect(page.getByRole("row", { name: /Approve Me Foods/ })).toHaveCount(0, { timeout: 30_000 });

  const mine1 = await ok<any[]>("GET", "/api/merchant-memberships", undefined, owner1.token);
  const mine2 = await ok<any[]>("GET", "/api/merchant-memberships", undefined, owner2.token);
  expect(mine1.find((m) => m.id === m1)?.kybStatus).toBe("rejected");
  expect(mine2.find((m) => m.id === m2)?.kybStatus).toBe("approved");
});

test("a dangerous action needs the danger code and a reason (suspend a contribution campaign)", async ({ page, context, watchdog }) => {
  watchdog.allow(/status of 4(03|28)/); // the API asks for the code (428) and refuses a wrong one (403)
  const organiser = await createAccount("ZW", { name: "Rumbi Chari" });
  const c = await ok<{ id: string; linkId: string }>("POST", "/api/campaigns", {
    title: "Suspicious fundraiser", campaignType: "funeral", currency: "USD",
    endDate: new Date(Date.now() + 7 * 86_400_000).toISOString(),
  }, organiser.token);

  await signIn(page, ADMIN.compliance, { mfa: true });
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible({ timeout: 30_000 });
  await page.goto(`${A}/contributions`);
  await settled(page);
  await page.getByRole("row", { name: /Suspicious fundraiser/ }).getByRole("button", { name: "Suspend" }).click();
  await page.getByRole("dialog").getByLabel("Reason (shown to the organiser)").fill("Reported as fraudulent by three contributors");
  await page.getByRole("dialog").getByRole("button", { name: "Suspend" }).click();

  // The API asks for the danger code: a wrong one is refused, the right one goes through.
  await confirmDanger(page, "999999", "Fraud reports, ticket E2E-1");
  await expect(page.getByText(/Wrong danger code/)).toBeVisible({ timeout: 30_000 });
  await confirmDanger(page, ADMIN.dangerCode, "Fraud reports, ticket E2E-1");
  await expect(page.getByRole("row", { name: /Suspicious fundraiser/ })).toContainText(/Suspended/, { timeout: 30_000 });

  // The public pay page now refuses contributions.
  const payer = await context.newPage();
  await payer.goto(`${URLS.pay}/${c.linkId}`);
  await expect(payer.getByText("BukkaPay has suspended this campaign. It can't take contributions.")).toBeVisible();
  await payer.close();
});

const PAGES = ["/", "/users", "/transactions", "/kyc", "/audit-logs", "/security", "/wallets", "/cards", "/website", "/legal",
  "/payment-links", "/merchants", "/broadcast", "/approvals", "/ledger", "/reconciliation", "/compliance", "/cross-border",
  "/fees", "/merchant-kyb", "/network/countries", "/network/currencies", "/network/custodians", "/network/providers",
  "/network/corridors", "/international-transfers", "/travel-operators", "/travel-routes", "/support-chat", "/enquiries",
  "/treasury", "/stokvels", "/trade-escrows", "/safeguarding", "/fx-desk", "/revenue", "/merchant-plans", "/agents",
  "/money-controls", "/settlements", "/analytics", "/help-desk", "/sms", "/contact-changes", "/features", "/marketplace",
  "/contributions", "/subscriptions", "/global-payouts", "/developer", "/organisation", "/manual"];

test("every console page loads without errors for an auditor", async ({ page, watchdog }) => {
  test.setTimeout(15 * 60_000);
  // An auditor views everything but changes nothing: pages may hide or refuse management panels (403).
  watchdog.allow(/status of 403/);
  await signIn(page, ADMIN.auditor);
  await expect(page.getByRole("button", { name: "Sign Out" })).toBeVisible({ timeout: 30_000 });
  for (const path of PAGES) {
    await page.goto(`${A}${path}`, { waitUntil: "load" });  // some pages poll, so never "network idle"
    await expect(page.locator("h1, h2").first(), path).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(500);  // let the page's first API calls land (errors are caught by the watchdog)
    await expect(page.locator("body"), path).not.toContainText(/Something went wrong|Unexpected Application Error/);
  }
});
