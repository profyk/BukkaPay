import { defineConfig, devices } from "@playwright/test";
import { resolve } from "node:path";

import { API_ENV, PORTS, PYTHON, ROOT, URLS } from "./env.mjs";

/**
 * BukkaPay E2E: the real web apps (production builds) against the real FastAPI app on a throwaway Postgres
 * database, with Paynow and Supabase e-mail codes replaced by e2e/fake-providers.mjs. Nothing reaches a real
 * provider or production.
 *
 * Before the first run (and after app changes) build the apps: `npm run build:apps`.
 * Then: `npm run test:e2e`. Playwright starts every server below and stops them afterwards.
 */
const CI = !!process.env.CI;
const app = (name: string) => resolve(ROOT, "apps", name);

export default defineConfig({
  testDir: "./tests/e2e",
  // One API and one database are shared: run files one at a time, tests in a file in order.
  fullyParallel: false,
  workers: 1,
  forbidOnly: CI,
  retries: CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: CI ? [["list"], ["html", { open: "never" }], ["github"]] : [["list"], ["html", { open: "never" }]],
  use: {
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    serviceWorkers: "block", // the admin console is a PWA: always test the freshly built files
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      name: "fake-providers",
      command: "node fake-providers.mjs",
      url: `${URLS.fake}/__e2e/health`,
      env: { FAKE_PROVIDERS_PORT: String(PORTS.fake), PAYNOW_INTEGRATION_KEY: API_ENV.PAYNOW_INTEGRATION_KEY },
      reuseExistingServer: false,
      stdout: "pipe",
    },
    {
      // Rebuilds bukkapay_e2e from the models + seeds, then serves the API (cwd e2e/: never reads backend/.env).
      name: "api",
      command: `"${PYTHON}" ../backend/scripts/e2e_server.py --port ${PORTS.api}`,
      url: `${URLS.api}/healthz`,
      env: API_ENV,
      timeout: 180_000,
      reuseExistingServer: false,
      stdout: "ignore", // request logs; errors still arrive on stderr
    },
    {
      name: "pay",
      command: `npx next start -p ${PORTS.pay}`,
      cwd: app("pay"),
      url: URLS.pay,
      timeout: 120_000,
      reuseExistingServer: false,
    },
    {
      name: "merchant",
      command: `npx next start -p ${PORTS.merchant}`,
      cwd: app("merchant"),
      url: `${URLS.merchant}/login`,
      timeout: 120_000,
      reuseExistingServer: false,
    },
    {
      name: "admin",
      command: `npx vite preview --config vite.config.ts --port ${PORTS.admin} --strictPort --host 127.0.0.1`,
      cwd: resolve(ROOT, "apps/admin/artifacts/bukkapay-admin"),
      env: { PORT: String(PORTS.admin), NODE_ENV: "production" },
      url: `http://127.0.0.1:${PORTS.admin}`,
      timeout: 120_000,
      reuseExistingServer: false,
    },
    {
      name: "website",
      command: `npx next start -p ${PORTS.website}`,
      cwd: app("website"),
      url: URLS.website,
      timeout: 120_000,
      reuseExistingServer: false,
    },
  ],
});
