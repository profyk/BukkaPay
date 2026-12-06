// Production builds of the web apps the E2E tests drive, pointed at the local E2E API.
// Usage: node build-apps.mjs [pay merchant website]
import { execSync } from "node:child_process";
import { resolve } from "node:path";

import { ROOT, WEB_BUILD_ENV } from "./env.mjs";

const apps = process.argv.slice(2).length ? process.argv.slice(2) : ["pay", "merchant", "website", "admin"];
for (const name of apps) {
  if (name === "admin") {  // Vite admin console (pnpm workspace): VITE_API_URL is inlined at build time
    console.log("▶ building admin for E2E");
    execSync("npx vite build --config vite.config.ts", {
      cwd: resolve(ROOT, "apps/admin/artifacts/bukkapay-admin"), stdio: "inherit",
      env: { ...process.env, NODE_ENV: "production", BASE_PATH: "/", VITE_API_URL: WEB_BUILD_ENV.NEXT_PUBLIC_API_URL,
             NODE_OPTIONS: process.env.NODE_OPTIONS || "--max-old-space-size=1100" },
    });
    continue;
  }
  console.log(`\n▶ building ${name} for E2E`);
  execSync("npx next build", {
    cwd: resolve(ROOT, "apps", name), stdio: "inherit",
    env: { ...process.env, ...WEB_BUILD_ENV, NODE_OPTIONS: process.env.NODE_OPTIONS || "--max-old-space-size=1100" },
  });
}
