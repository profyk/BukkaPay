/**
 * Bulk payouts in the merchant dashboard, end to end against the real API and ledger:
 * a verified business funds its balance (Yellow Card MOCK bank deposit, completed by its signed webhook),
 * uploads a CSV, sees every row checked (bad rows explained), submits with its PIN, and each valid row becomes a
 * real merchant payout held from the balance; results download as CSV. A malformed file is refused clearly.
 * Payout rails are the built-in mock (no real money); the worker isn't needed for these checks.
 */
import { readFile } from "node:fs/promises";

import { URLS } from "../../env.mjs";
import { adminHeaders, createAccount, ok, PIN, type Account } from "./support/api";
import { expect, settled, test } from "./support/fixtures";

const M = URLS.merchant;
const TOKEN_KEY = "bukkapay_merchant_token";
const HEADER = "first_name,last_name,country,method,account_number,bank_code,bank_name,branch_code,msisdn,operator,amount,purpose,reference";

test.describe.configure({ mode: "serial" });

let owner: Account;
let mid: string;

test.beforeAll(async () => {
  owner = await createAccount("ZA", { business: true, name: "Ayanda Khumalo" });
  mid = (await ok<{ id: string }>("POST", "/api/merchants", { businessName: "Khumalo Logistics", businessType: "retail" },
                                  owner.token)).id;
  await ok("POST", `/api/merchants/${mid}/kyb`, {
    registrationNumber: "2024/777/07", businessAddress: "3 Main Rd, Durban", countryCode: "za",
    businessCategory: "logistics", contactEmail: "ops@example.com", contactPhone: "+27 82 555 0199",
    directors: [{ fullName: "Ayanda Khumalo", idNumber: "8001015009087" }],
    documents: ["registration_certificate", "proof_of_address", "director_id"].map((type) => ({ type, url: `https://files.example/${type}.pdf` })),
  }, owner.token);
  await ok("POST", `/api/admin/merchants/${mid}/kyb`, { approve: true }, undefined, adminHeaders());
  // Fund the business balance: a bank deposit through Yellow Card's mock, completed by its signed webhook.
  const dep = await ok<{ reference: string }>("POST", `/api/merchants/${mid}/float/topup`, { amount: "1000.00" }, owner.token);
  await ok("POST", "/api/dev/yellowcard/simulate", { reference: dep.reference }, owner.token);
});

test.beforeEach(async ({ page }) => {
  await page.addInitScript(([k, t]) => window.localStorage.setItem(k, t), [TOKEN_KEY, owner.token]);
});

async function upload(page: import("@playwright/test").Page, name: string, csv: string) {
  await page.goto(`${M}/m/${mid}/bulk-payouts`);
  await settled(page);
  await expect(page.getByLabel("Pay from").locator("option", { hasText: "ZAR" })).toHaveCount(1);
  await page.getByLabel("Batch name").fill(name);
  await page.getByLabel("CSV file").setInputFiles({ name: "payouts.csv", mimeType: "text/csv", buffer: Buffer.from(csv) });
  await page.getByRole("button", { name: "Check file" }).click();
}

test("upload, see every row checked, submit with PIN, payments created, results downloadable", async ({ page }) => {
  const balanceBefore = Number((await ok<any[]>("GET", `/api/merchants/${mid}/global-payouts/overview`, undefined, owner.token)
    .then((o: any) => o.balances.find((b: any) => b.currency === "ZAR").balance)));
  const csv = [HEADER,
    "Thandi,Mokoena,ZA,bank,62012345678,fnb,FNB,250655,,,120.00,salary,EMP-001",
    "Sipho,Dube,ZA,bank,62098765432,fnb,FNB,250655,,,80.50,salary,EMP-002",
    "Bad,Row,ZA,bank,12,fnb,FNB,250655,,,10.00,salary,EMP-003"].join("\n") + "\n";
  await upload(page, "March salaries", csv);

  await expect(page.getByText("File checked. Review the rows below, then submit.")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("heading", { name: "March salaries" })).toBeVisible();
  await expect(page.getByText("2 of 3")).toBeVisible();
  const bad = page.getByRole("row", { name: /^3 / });
  await expect(bad).toContainText("invalid");
  await expect(page.getByText(/1 row\(s\) have errors and won't be paid/)).toBeVisible();
  await expect(page.getByText("•••5678")).toBeVisible(); // masked, never the full account number

  await page.getByRole("button", { name: "Submit batch" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("checkbox").check();
  await dialog.getByLabel("Your PIN").fill(PIN);
  await dialog.getByRole("button", { name: "Submit batch" }).click();
  await expect(page.getByText(/Done\. Rows are being paid/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("2 / 0")).toBeVisible(); // paid / failed
  await expect(page.getByRole("row", { name: /^1 / })).toContainText(/MPO-/);

  // The money for both rows (plus fees) is held from the business balance; nothing for the bad row.
  const after = Number((await ok<any>("GET", `/api/merchants/${mid}/global-payouts/overview`, undefined, owner.token))
    .balances.find((b: any) => b.currency === "ZAR").balance);
  expect(balanceBefore - after).toBeGreaterThanOrEqual(200.5);
  expect(balanceBefore - after).toBeLessThan(200.5 + 50);

  // Results file: one line per row with the payment references, no full account numbers.
  const [download] = await Promise.all([page.waitForEvent("download"),
                                        page.getByRole("button", { name: "Download results" }).click()]);
  const text = await readFile((await download.path())!, "utf8");
  expect(text).toContain("EMP-001");
  expect(text).toMatch(/MPO-/);
  expect(text).not.toContain("62012345678");

  // Listed with its status.
  await expect(page.getByRole("row", { name: /March salaries/ })).toContainText("completed");
});

test("a file without the required columns is refused with a clear message", async ({ page, watchdog }) => {
  watchdog.allow(/status of 400/);
  await upload(page, "Broken file", "name,amount\nSomeone,10\n");
  // "name" is accepted as first_name, so the missing one is last_name.
  await expect(page.getByText("Missing column: last_name. Download the template to see the columns.")).toBeVisible({ timeout: 30_000 });
});

test("a batch bigger than the balance is refused before anything moves", async ({ page, watchdog }) => {
  watchdog.allow(/status of 409/);
  await upload(page, "Too big", [HEADER, "Big,Payment,ZA,bank,62011112222,fnb,FNB,250655,,,99999.00,salary,X"].join("\n") + "\n");
  await expect(page.getByText("File checked. Review the rows below, then submit.")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Submit batch" }).click();
  await page.getByLabel("Your PIN").fill(PIN);
  await page.getByRole("button", { name: "Submit batch" }).last().click();
  await expect(page.getByText(/Not enough ZAR for this batch/)).toBeVisible();
  await expect(page.getByText("Checked, not submitted")).toBeVisible();
});
