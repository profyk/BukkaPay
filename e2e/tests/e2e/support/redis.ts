/**
 * Clear the API's per-IP rate-limit counters in the E2E Redis database between tests. In E2E every request comes
 * from 127.0.0.1, so one full run would hit production-sized limits (sign-up, admin sign-in). Only `ratelimit:*`
 * keys are removed (sessions, idempotency and lockouts are untouched); the limiter itself is tested in the backend.
 * Minimal RESP over a socket: no client library needed.
 */
import { connect } from "node:net";

import { API_ENV } from "../../../env.mjs";

const SCRIPT = "local n=0 for _,k in ipairs(redis.call('keys','ratelimit:*')) do redis.call('del',k) n=n+1 end return n";

function resp(...args: string[]): string {
  return `*${args.length}\r\n` + args.map((a) => `$${Buffer.byteLength(a)}\r\n${a}\r\n`).join("");
}

export function clearRateLimits(): Promise<void> {
  const url = new URL(API_ENV.REDIS_URL);
  const db = url.pathname.replace("/", "") || "0";
  return new Promise((resolve, reject) => {
    const sock = connect(Number(url.port || 6379), url.hostname, () => {
      sock.write(resp("SELECT", db) + resp("EVAL", SCRIPT, "0"));
    });
    let buf = "";
    sock.setTimeout(5000, () => { sock.destroy(); reject(new Error("redis timeout")); });
    sock.on("data", (d) => {
      buf += d.toString();
      const replies = buf.split("\r\n").filter((l) => /^[+:-]/.test(l));
      if (replies.some((l) => l.startsWith("-"))) { sock.destroy(); reject(new Error(`redis: ${buf.trim()}`)); return; }
      if (replies.length >= 2) { sock.end(); resolve(); }
    });
    sock.on("error", reject);
  });
}
