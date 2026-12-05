// Fake external providers for E2E tests: nothing in a test run ever reaches a real provider.
//
//   Paynow (Zimbabwe)  POST /interface/initiatetransaction | /interface/remotetransaction, POST /Interface/CheckPayment/?guid=
//                      Signed exactly like Paynow (SHA-512 of the raw values + integration key, uppercase hex) and
//                      posts a signed status update to the API's resulturl, like the real one.
//                      Test numbers (Paynow's own): 0771111111 → Paid after ~1 s · 0773333333 → Cancelled ·
//                      0774444444 → refused at initiation ("Insufficient balance").
//   Supabase Auth      POST /auth/v1/otp (stores a 6-digit code), POST /auth/v1/verify
//   Test helpers       GET /__e2e/otp?email=…  → { code }      GET /__e2e/health
//
// Start: node fake-providers.mjs   (PORT, PAYNOW_INTEGRATION_KEY from the environment)
import { createHash, randomInt } from "node:crypto";
import { createServer } from "node:http";

const PORT = Number(process.env.FAKE_PROVIDERS_PORT || 4010);
const KEY = process.env.PAYNOW_INTEGRATION_KEY || "e2e-paynow-key";
const BASE = `http://127.0.0.1:${PORT}`;

const otps = new Map(); // email → code
const txs = new Map(); // reference → { amount, status, resulturl, pollurl }

const hash = (values) => createHash("sha512").update(values.join("") + KEY, "utf8").digest("hex").toUpperCase();
const signed = (pairs) => new URLSearchParams([...pairs, ["hash", hash(pairs.map(([, v]) => v))]]).toString();

function verifyRequest(params) {
  const pairs = [...params.entries()];
  const given = pairs.find(([k]) => k === "hash")?.[1] || "";
  return hash(pairs.filter(([k]) => k !== "hash").map(([, v]) => v)) === given.toUpperCase();
}

const statusMessage = (ref) => {
  const t = txs.get(ref);
  return signed([["reference", ref], ["paynowreference", `PN${ref.slice(-6)}`], ["amount", t.amount],
                 ["status", t.status], ["pollurl", t.pollurl]]);
};

async function postUpdate(ref) {
  const t = txs.get(ref);
  try {
    await fetch(t.resulturl, { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" },
                               body: statusMessage(ref) });
  } catch (e) {
    console.error("[fake-paynow] status update failed", e.message);
  }
}

const read = (req) => new Promise((resolve) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => resolve(b)); });
const send = (res, code, body, type = "application/x-www-form-urlencoded") => {
  res.writeHead(code, { "Content-Type": type });
  res.end(typeof body === "string" ? body : JSON.stringify(body));
};

createServer(async (req, res) => {
  const url = new URL(req.url, BASE);
  const body = await read(req);
  const path = url.pathname.toLowerCase();

  if (path === "/__e2e/health") return send(res, 200, { ok: true }, "application/json");
  // Every Paynow payment started (for "a double tap starts one payment" checks).
  if (path === "/__e2e/paynow") {
    return send(res, 200, [...txs.entries()].map(([reference, t]) => ({ reference, amount: t.amount, status: t.status })), "application/json");
  }
  if (path === "/__e2e/otp") {
    const code = otps.get((url.searchParams.get("email") || "").toLowerCase());
    return code ? send(res, 200, { code }, "application/json") : send(res, 404, { error: "no code" }, "application/json");
  }

  // ── Supabase Auth (email one-time codes) ──
  if (path === "/auth/v1/otp" && req.method === "POST") {
    const { email } = JSON.parse(body || "{}");
    otps.set(String(email).toLowerCase(), String(randomInt(0, 1_000_000)).padStart(6, "0"));
    return send(res, 200, {}, "application/json");
  }
  if (path === "/auth/v1/verify" && req.method === "POST") {
    const { email, token } = JSON.parse(body || "{}");
    const ok = otps.get(String(email).toLowerCase()) === String(token);
    if (!ok) return send(res, 400, { error: "invalid code" }, "application/json");
    otps.delete(String(email).toLowerCase());
    return send(res, 200, { user: { email } }, "application/json");
  }

  // ── Paynow ──
  if ((path === "/interface/initiatetransaction" || path === "/interface/remotetransaction") && req.method === "POST") {
    const params = new URLSearchParams(body);
    if (!verifyRequest(params)) return send(res, 200, "status=Error&error=Invalid+hash");
    const ref = params.get("reference");
    const phone = params.get("phone");
    if (phone === "0774444444") return send(res, 200, "status=Error&error=Insufficient+balance");
    const pollurl = `${BASE}/Interface/CheckPayment/?guid=${encodeURIComponent(ref)}`;
    txs.set(ref, { amount: params.get("amount"), status: "Sent", resulturl: params.get("resulturl"), pollurl });
    const out = [["status", "Ok"]];
    if (path === "/interface/initiatetransaction") out.push(["browserurl", `${BASE}/Payment/ConfirmPayment/${ref}`]);
    out.push(["pollurl", pollurl], ["paynowreference", `PN${ref.slice(-6)}`]);
    if (params.get("method") === "innbucks") out.push(["authorizationcode", "123456789"], ["authorizationexpires", "5-Dec-2026 10:00"]);
    send(res, 200, signed(out));
    // The customer "approves on their phone" a moment later.
    if (phone === "0771111111") setTimeout(() => { txs.get(ref).status = "Paid"; postUpdate(ref); }, 1000);
    if (phone === "0773333333") setTimeout(() => { txs.get(ref).status = "Cancelled"; postUpdate(ref); }, 1000);
    return;
  }
  if (path === "/interface/checkpayment/" || path === "/interface/checkpayment") {
    const ref = url.searchParams.get("guid");
    if (!txs.has(ref)) return send(res, 200, "status=Error&error=Not+found");
    return send(res, 200, statusMessage(ref));
  }
  send(res, 404, { error: `fake-providers: no route ${req.method} ${url.pathname}` }, "application/json");
}).listen(PORT, "127.0.0.1", () => console.log(`fake-providers listening on ${BASE}`));
