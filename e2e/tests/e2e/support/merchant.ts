/** A verified (KYB approved), funded South African business, created through the real API. */
import { adminHeaders, createAccount, ok, type Account } from "./api";

export const MERCHANT_TOKEN_KEY = "bukkapay_merchant_token";

export async function fundedMerchant(name = "Crawl Test Traders"): Promise<{ owner: Account; mid: string }> {
  const owner = await createAccount("ZA", { business: true, name: "Crawl Owner" });
  const mid = (await ok<{ id: string }>("POST", "/api/merchants", { businessName: name, businessType: "retail" }, owner.token)).id;
  await ok("POST", `/api/merchants/${mid}/kyb`, {
    registrationNumber: "2024/888/07", businessAddress: "9 Long St, Cape Town", countryCode: "za",
    businessCategory: "retail", contactEmail: "crawl@example.com", contactPhone: "+27 82 555 0177",
    directors: [{ fullName: "Crawl Owner", idNumber: "8001015009087" }],
    documents: ["registration_certificate", "proof_of_address", "director_id"].map((type) => ({ type, url: `https://files.example/${type}.pdf` })),
  }, owner.token);
  await ok("POST", `/api/admin/merchants/${mid}/kyb`, { approve: true }, undefined, adminHeaders());
  // A bank deposit through Yellow Card's mock (non-production), completed by its signed webhook.
  const dep = await ok<{ reference: string }>("POST", `/api/merchants/${mid}/float/topup`, { amount: "1000.00" }, owner.token);
  await ok("POST", "/api/dev/yellowcard/simulate", { reference: dep.reference }, owner.token);
  return { owner, mid };
}
