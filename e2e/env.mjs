/**
 * One place for every port, URL and test-only value, shared by playwright.config.ts (to start the servers)
 * and the tests. Nothing here is a real credential: the Paynow key, admin key and Supabase key only work
 * against the local fake providers and the throwaway `bukkapay_e2e` database.
 */
import { existsSync } from "node:fs";
import { resolve } from "node:path";

export const ROOT = resolve(import.meta.dirname, "..");

export const PORTS = { api: 5055, fake: 4010, merchant: 3001, website: 3002, pay: 3003, admin: 3004 };

export const URLS = {
  api: `http://127.0.0.1:${PORTS.api}`,
  fake: `http://127.0.0.1:${PORTS.fake}`,
  merchant: `http://localhost:${PORTS.merchant}`,
  website: `http://localhost:${PORTS.website}`,
  pay: `http://localhost:${PORTS.pay}`,
  admin: `http://localhost:${PORTS.admin}`,
};

export const ADMIN_MASTER_KEY = "e2e-master-key";
export const PAYNOW_KEY = "e2e-paynow-key";



/** Admin console users seeded by e2e_server.py (test-only; the TOTP secret is a fixed base32 test value). */
export const ADMIN = {
  password: "E2e-admin-pass-1234", // gitleaks:allow (test-only; seeded into the throwaway E2E database)
  totpSecret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", // gitleaks:allow (well-known TOTP test vector; E2E database only)
  dangerCode: "246810",
  compliance: "compliance@e2e.test",
  support: "support@e2e.test",
  auditor: "auditor@e2e.test",
};

/** Environment for the API launched by backend/scripts/e2e_server.py. */
/** @type {Record<string, string>} */
export const API_ENV = {
  ENV: "development",
  DATABASE_URL: process.env.E2E_DATABASE_URL || "postgresql://bukkapay@localhost:55432/bukkapay_e2e",
  REDIS_URL: process.env.E2E_REDIS_URL || "redis://localhost:6379/15",
  SECRET_KEY: "e2e-secret-key-not-for-production",
  ADMIN_API_KEY: ADMIN_MASTER_KEY,
  ALLOWED_ORIGINS: [URLS.merchant, URLS.website, URLS.pay, URLS.admin].join(","),
  E2E_ADMIN_PASSWORD: ADMIN.password,
  E2E_ADMIN_TOTP_SECRET: ADMIN.totpSecret,
  E2E_ADMIN_DANGER_CODE: ADMIN.dangerCode,
  APP_URL: "http://localhost:8081",
  API_BASE_URL: URLS.api,
  PAY_WEB_URL: URLS.pay,
  FX_FEED_ENABLED: "false",
  // Paynow → the local fake (PAYNOW_API_BASE is ignored in production by the API itself).
  PAYNOW_MODE: "test",
  PAYNOW_INTEGRATION_ID: "1201",
  PAYNOW_INTEGRATION_KEY: PAYNOW_KEY,
  PAYNOW_AUTH_EMAIL: "merchant@e2e.test",
  PAYNOW_API_BASE: URLS.fake,
  // Yellow Card and payout rails in their built-in mock modes (the launcher refuses anything else).
  YELLOWCARD_ENV: "mock",
  PAYOUT_RAIL: "mock",
  // Supabase e-mail codes → the local fake.
  SUPABASE_URL: URLS.fake,
  SUPABASE_ANON_KEY: "e2e-anon-key",
  WEBAUTHN_RP_ID: "localhost",
  WEBAUTHN_ORIGIN: URLS.merchant,
};

/** The backend's Python: the local virtualenv if present, else whatever `python` is (CI). */
export const PYTHON = process.env.E2E_PYTHON
  || [resolve(ROOT, "backend/.venv/Scripts/python.exe"), resolve(ROOT, "backend/.venv/bin/python")].find(existsSync)
  || "python";

/** Environment the web apps are BUILT with (Next inlines NEXT_PUBLIC_* at build time). */
/** @type {Record<string, string>} */
export const WEB_BUILD_ENV = {
  NEXT_PUBLIC_API_URL: URLS.api,
  NEXT_PUBLIC_APP_URL: "http://localhost:8081",
  NEXT_PUBLIC_SITE_URL: URLS.website,
  NEXT_PUBLIC_MERCHANT_URL: URLS.merchant,
  NEXT_TELEMETRY_DISABLED: "1",
};
