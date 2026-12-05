/**
 * Merchant authentication, through the UI: sign-up with e-mail confirmation (code from the fake Supabase),
 * session persistence across reloads, protected-route redirects, sign-out, wrong password, duplicate e-mail
 * and client-side validation.
 */
import { randomInt } from "node:crypto";

import { URLS } from "../../env.mjs";
import { createAccount, emailCode, PASSWORD, uniqueEmail, uniqueUsername } from "./support/api";
import { expect, settled, test } from "./support/fixtures";

const M = URLS.merchant;

/** The sign-up form is usable once React has hydrated and the countries came from the API. */
async function openSignup(page: import("@playwright/test").Page) {
  await page.goto(`${M}/signup`);
  await expect(page.getByLabel(/^Country/).locator("option", { hasText: "South Africa" })).toHaveCount(1);
}

test("sign up, confirm e-mail, stay signed in, sign out", async ({ page, watchdog }) => {
  // The last step opens a protected page after signing out: the API's 401 there is the expected redirect cause.
  watchdog.allow(/status of 401/);
  const email = uniqueEmail("signup");
  await openSignup(page);
  await page.getByLabel(/^Your full name/).fill("Thandi Nkosi");
  await page.getByLabel(/^Business email/).fill(email);
  await page.getByLabel(/^Username/).fill(uniqueUsername("ui"));
  await page.getByLabel(/^Country/).selectOption("ZA");
  await page.getByLabel(/^Phone number/).fill(`82${String(randomInt(1e7)).padStart(7, "0")}`);
  await page.getByLabel(/^Password/).fill(PASSWORD);
  await page.getByRole("checkbox").check();
  await expect(page.getByLabel(/^Username/)).not.toHaveValue("");
  await expect(page.getByLabel(/^Phone number/)).not.toHaveValue("");
  await page.getByRole("button", { name: "Create business account" }).click();

  // The confirmation dialog takes the code the (fake) e-mail service received.
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("heading", { name: "Confirm your email" })).toBeVisible({ timeout: 30_000 }); // sign-up hashes the password
  await dialog.getByLabel("6-digit code").fill(await emailCode(email));
  await dialog.getByRole("button", { name: "Confirm" }).click();

  await expect(page).toHaveURL(/\/businesses$/);
  await expect(page.getByRole("button", { name: "Register a business" })).toBeVisible();

  // Session survives a reload.
  await page.reload();
  await expect(page.getByRole("button", { name: "Register a business" })).toBeVisible();

  // Sign out → back to sign-in; the protected page now redirects there.
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto(`${M}/businesses`);
  await expect(page).toHaveURL(/\/login$/);
});

test("sign in with password; wrong password is refused with a message", async ({ page, watchdog }) => {
  watchdog.allow(/401|Failed to load resource/); // the refused sign-in answers 401
  const acct = await createAccount("ZA", { business: true });
  await page.goto(`${M}/login`);
  await page.getByLabel("Email").fill(acct.email);
  await page.getByLabel(/^Password/).fill("wrong-password-1");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/Invalid email or password/)).toBeVisible();
  await expect(page).toHaveURL(/\/login$/);

  await page.getByLabel(/^Password/).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/businesses$/);
});

test("protected pages redirect to sign-in without a session", async ({ page, watchdog }) => {
  watchdog.allow(/401|Failed to load resource/);
  await page.goto(`${M}/businesses`);
  await expect(page).toHaveURL(/\/login$/);
});

test("sign-up validation: weak password and missing terms keep the button disabled", async ({ page }) => {
  await openSignup(page);
  await page.getByLabel(/^Your full name/).fill("Val Idation");
  await page.getByLabel(/^Business email/).fill("not-an-email");
  await page.getByLabel(/^Password/).fill("short");
  await expect(page.getByText("At least 8 characters, with letters and numbers")).toBeVisible();
  await expect(page.getByRole("button", { name: "Create business account" })).toBeDisabled();
  await expect(page.getByText(/Still needed:.*a valid email/)).toBeVisible();
});

test("an e-mail that already has an account is refused", async ({ page, watchdog }) => {
  watchdog.allow(/40\d|Failed to load resource/);
  const existing = await createAccount("ZA", { business: true });
  await openSignup(page);
  await page.getByLabel(/^Your full name/).fill("Dup Licate");
  await page.getByLabel(/^Business email/).fill(existing.email);
  await page.getByLabel(/^Username/).fill(uniqueUsername("dup"));
  await page.getByLabel(/^Country/).selectOption("ZA");
  await page.getByLabel(/^Phone number/).fill(`83${String(randomInt(1e7)).padStart(7, "0")}`);
  await page.getByLabel(/^Password/).fill(PASSWORD);
  await page.getByRole("checkbox").check();
  await expect(page.getByLabel(/^Username/)).not.toHaveValue("");
  await expect(page.getByLabel(/^Phone number/)).not.toHaveValue("");
  await page.getByRole("button", { name: "Create business account" }).click();
  await expect(page.getByText("Email already registered")).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
