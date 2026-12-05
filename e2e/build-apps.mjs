// Production builds of the web apps the E2E tests drive, pointed at the local E2E API.
// Usage: node build-apps.mjs [pay merchant website]
import { execSync } from "node:child_process";
import { resolve } from "node:path";

import { ROOT, WEB_BUILD_ENV } from "./env.mjs";

const apps = process.argv.slice(2).length ? process.argv.slice(2) : ["pay", "merchant", "website"];
for (const name of apps) {
  console.log(`\n▶ building ${name} for E2E`);
  execSync("npx next build", {
    cwd: resolve(ROOT, "apps", name), stdio: "inherit",
    env: { ...process.env, ...WEB_BUILD_ENV, NODE_OPTIONS: process.env.NODE_OPTIONS || "--max-old-space-size=1100" },
  });
}
