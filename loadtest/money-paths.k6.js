// k6 load test for BukkaPay's money paths. Run against STAGING only, never production:
//   BASE=https://staging-api.bukkapay.com TOKEN_A=... TOKEN_B_ID=... CARD_A=... PIN=1234 k6 run money-paths.k6.js
// TOKEN_A: a test customer's bearer token with a funded wallet (CARD_A); TOKEN_B_ID: another test user's id.
// LINK_ID (optional): a payment link id to load the public pay page.
import http from "k6/http";
import { check, sleep } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

const BASE = __ENV.BASE;
const auth = { headers: { Authorization: `Bearer ${__ENV.TOKEN_A}`, "Content-Type": "application/json" } };

export const options = {
  scenarios: {
    browse: { executor: "constant-arrival-rate", rate: 50, timeUnit: "1s", duration: "3m", preAllocatedVUs: 50, exec: "browse" },
    transfers: { executor: "ramping-arrival-rate", startRate: 2, timeUnit: "1s", preAllocatedVUs: 30,
                 stages: [{ target: 20, duration: "1m" }, { target: 20, duration: "2m" }], exec: "transfer" },
    paypage: { executor: "constant-arrival-rate", rate: 20, timeUnit: "1s", duration: "3m", preAllocatedVUs: 20, exec: "payPage" },
  },
  thresholds: {
    "http_req_failed{scenario:browse}": ["rate<0.01"],
    "http_req_duration{scenario:browse}": ["p(95)<400"],
    "http_req_duration{scenario:transfers}": ["p(95)<800"],
    "checks{scenario:transfers}": ["rate>0.99"],
  },
};

export function browse() {
  const r = http.get(`${BASE}/api/cards`, auth);
  check(r, { "cards 200": (x) => x.status === 200 });
  http.get(`${BASE}/api/transactions?limit=20`, auth);
}

export function transfer() {
  // Tiny amounts, same idempotency key retried once: the second must replay, never pay twice.
  const key = uuidv4();
  const body = JSON.stringify({ fromCardId: __ENV.CARD_A, toUserId: __ENV.TOKEN_B_ID, amount: "1.00", pin: __ENV.PIN });
  const params = { headers: { ...auth.headers, "Idempotency-Key": key } };
  const r1 = http.post(`${BASE}/api/transfer`, body, params);
  const r2 = http.post(`${BASE}/api/transfer`, body, params);
  check(r1, { "transfer ok or limited": (x) => [200, 402, 403, 429].includes(x.status) });
  check(r2, { "retry replayed or in flight": (x) => x.headers["Idempotent-Replayed"] === "true" || x.status === 409 || x.status === 429 });
  sleep(0.2);
}

export function payPage() {
  if (!__ENV.LINK_ID) return;
  const r = http.get(`${BASE}/api/payment-links/${__ENV.LINK_ID}`);
  check(r, { "link 200": (x) => x.status === 200 });
}
