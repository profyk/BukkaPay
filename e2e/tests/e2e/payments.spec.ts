/**
 * Payments on the public pay page, end to end through the real API, ledger and database:
 *  - a Zimbabwe contribution paid with EcoCash through Paynow (the FAKE Paynow in fake-providers.mjs signs its
 *    replies and posts the status update to the API's webhook, like the real one): paid, cancelled, refused,
 *    validation errors and a double tap that must start only one payment;
 *  - a South African payment link paid by card through the acquirer's SANDBOX (outside production only).
 * No real provider and no real money is involved.
 */
import { URLS } from "../../env.mjs";
import { createAccount, ok, type Account } from "./support/api";
import { expect, settled, test } from "./support/fixtures";

const inDays = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString();

async function newCampaign(organiser: Account, title: string) {
  return ok<{ id: string; linkId: string }>("POST", "/api/campaigns", {
    title, campaignType: "funeral", currency: "USD", endDate: inDays(7), beneficiaryNote: "For the Moyo family",
  }, organiser.token);
}

const raised = async (organiser: Account, campaignId: string) =>
  ok<{ raisedTotal: string; contributionsList: { method: string; amount: string }[] }>(
    "GET", `/api/campaigns/${campaignId}`, undefined, organiser.token);

async function fillPaynow(page: import("@playwright/test").Page, opts: { amount: string; phone: string }) {
  await page.getByRole("radio", { name: /EcoCash, OneMoney, InnBucks, O'mari or card/ }).click();
  await page.getByRole("radio", { name: "EcoCash", exact: true }).click();
  await page.getByLabel(/^Amount in USD/).fill(opts.amount);
  await page.getByLabel("Mobile number you'll pay from").fill(opts.phone);
  await page.getByLabel("Your name").fill("Rudo Chikore");
  await page.getByLabel(/^Email/).fill("rudo@e2e.test");
}

test.describe("Paynow (Zimbabwe) contribution", () => {
  let organiser: Account;
  test.beforeAll(async () => { organiser = await createAccount("ZW", { name: "Tendai Moyo" }); });

  test("the page says where the money lands, and an EcoCash payment completes", async ({ page }) => {
    const c = await newCampaign(organiser, "Funeral of Mbuya Moyo");
    await page.goto(`${URLS.pay}/${c.linkId}`);
    await settled(page);
    await expect(page.getByRole("heading", { name: "Funeral of Mbuya Moyo" })).toBeVisible();
    const where = page.getByRole("region", { name: "Where your money goes" });
    await expect(where).toContainText("Tendai Moyo");
    await expect(where).toContainText("BukkaPay wallet (USD)");
    await expect(page.getByText(/Ends in/)).toBeVisible();
    await expect(page.getByText("Paynow test mode: no real money moves.").or(page.getByText(/EcoCash/)).first()).toBeVisible();

    await fillPaynow(page, { amount: "20", phone: "0771111111" });
    await page.getByRole("button", { name: /^Give \$20[.,]00/ }).click();
    await expect(page.getByText("Check your phone.")).toBeVisible();
    // The fake Paynow "approves" after ~1 s and calls the webhook; the page polls the API.
    await expect(page.getByRole("heading", { name: "Payment sent" })).toBeVisible({ timeout: 20_000 });

    const r = await raised(organiser, c.id);
    expect(r.raisedTotal).toBe("20.00");
    expect(r.contributionsList[0].method).toBe("ecocash");
    const wallet = (await ok<any[]>("GET", "/api/cards", undefined, organiser.token))[0];
    expect(Number(wallet.balance)).toBeGreaterThan(0); // landed in the organiser's wallet (less the fee)
  });

  test("a cancelled EcoCash payment is reported and nothing is credited", async ({ page }) => {
    const c = await newCampaign(organiser, "Church roof fund");
    await page.goto(`${URLS.pay}/${c.linkId}`);
    await settled(page);
    await fillPaynow(page, { amount: "5", phone: "0773333333" });
    await page.getByRole("button", { name: /^Give \$5[.,]00/ }).click();
    await expect(page.getByText("The payment wasn't completed. No money was taken by BukkaPay.")).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
    expect((await raised(organiser, c.id)).raisedTotal).toBe("0.00");
  });

  test("Paynow refusing the payment shows its reason", async ({ page, watchdog }) => {
    watchdog.allow(/502|Failed to load resource/); // the API reports Paynow's refusal as 502
    const c = await newCampaign(organiser, "Wedding gifts");
    await page.goto(`${URLS.pay}/${c.linkId}`);
    await settled(page);
    await fillPaynow(page, { amount: "5", phone: "0774444444" });
    await page.getByRole("button", { name: /^Give \$5[.,]00/ }).click();
    await expect(page.getByText(/Insufficient balance/)).toBeVisible();
    await expect(page.getByText("Check your phone.")).toHaveCount(0);
  });

  test("validation: below the minimum and a missing phone number never reach Paynow", async ({ page }) => {
    const c = await newCampaign(organiser, "School trip");
    const before = (await (await fetch(`${URLS.fake}/__e2e/paynow`)).json()).length;
    await page.goto(`${URLS.pay}/${c.linkId}`);
    await settled(page);
    await page.getByRole("radio", { name: /EcoCash, OneMoney, InnBucks, O'mari or card/ }).click();
    await page.getByLabel("Your name").fill("Rudo Chikore");
    await page.getByLabel(/^Amount in USD/).fill("0.50");
    await page.getByLabel("Mobile number you'll pay from").fill("0771111111");
    await page.getByRole("button", { name: /^Give/ }).click();
    await expect(page.getByText(/Enter an amount of at least/)).toBeVisible();
    await page.getByLabel(/^Amount in USD/).fill("10");
    await page.getByLabel("Mobile number you'll pay from").fill("");
    await page.getByRole("button", { name: /^Give/ }).click();
    await expect(page.getByText(/Enter the mobile number you'll pay from/)).toBeVisible();
    const after = (await (await fetch(`${URLS.fake}/__e2e/paynow`)).json()).length;
    expect(after).toBe(before);
  });

  test("a double tap on Give starts exactly one Paynow payment", async ({ page }) => {
    const c = await newCampaign(organiser, "Community borehole");
    const before = (await (await fetch(`${URLS.fake}/__e2e/paynow`)).json()).length;
    await page.goto(`${URLS.pay}/${c.linkId}`);
    await settled(page);
    await fillPaynow(page, { amount: "7", phone: "0771111111" });
    await page.getByRole("button", { name: /^Give \$7[.,]00/ }).dblclick();
    await expect(page.getByRole("heading", { name: "Payment sent" })).toBeVisible({ timeout: 20_000 });
    const after = (await (await fetch(`${URLS.fake}/__e2e/paynow`)).json()).length;
    expect(after - before).toBe(1);
    expect((await raised(organiser, c.id)).raisedTotal).toBe("7.00");
  });
});

test.describe("card payment (acquirer sandbox)", () => {
  let owner: Account;
  test.beforeAll(async () => { owner = await createAccount("ZA", { name: "Sipho Mokoena" }); });

  const newLink = (description: string) =>
    ok<{ id: string }>("POST", "/api/payment-links", { amount: "50.00", description }, owner.token);

  test("a card payment completes and the link shows as paid", async ({ page }) => {
    const link = await newLink("Plumbing call-out");
    await page.goto(`${URLS.pay}/${link.id}`);
    await settled(page);
    await expect(page.getByText("Sipho Mokoena").first()).toBeVisible();
    await page.getByRole("radio", { name: /Debit or credit card/ }).click();
    await page.getByLabel("Your name").fill("Card Payer");
    await page.getByRole("button", { name: /by card$/ }).click();
    await expect(page.getByText("Test mode.")).toBeVisible();
    await page.getByRole("button", { name: "Simulate successful payment" }).click();
    await expect(page.getByRole("heading", { name: "Payment sent" })).toBeVisible();
    const mine = await ok<{ amountPaid: string; status: string }>("GET", `/api/payment-links/${link.id}`, undefined, owner.token);
    expect(mine.amountPaid).toBe("50.00");
    expect(mine.status).toBe("paid");
  });

  test("a declined card leaves the link unpaid and says no money was taken", async ({ page }) => {
    const link = await newLink("Garden service");
    await page.goto(`${URLS.pay}/${link.id}`);
    await settled(page);
    await page.getByRole("radio", { name: /Debit or credit card/ }).click();
    await page.getByLabel("Your name").fill("Card Payer");
    await page.getByRole("button", { name: /by card$/ }).click();
    await page.getByRole("button", { name: "Simulate declined card" }).click();
    await expect(page.getByText("The card payment was declined. No money was taken.")).toBeVisible();
    const mine = await ok<{ amountPaid: string }>("GET", `/api/payment-links/${link.id}`, undefined, owner.token);
    expect(mine.amountPaid).toBe("0.00");
  });
});
