import axios from "axios";
import { askForDangerCode, describeAction } from "./danger";
import { HUMAN_CHECKED, takeHumanToken } from "@/lib/turnstile";

const apiBase = import.meta.env.VITE_API_URL
  ? `${import.meta.env.VITE_API_URL}/api`
  : "/api";

export const api = axios.create({
  baseURL: apiBase,
  headers: {
    "Content-Type": "application/json",
  },
});

api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem("bukkapay_token");
    if (token && config.headers) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    if (config.headers && HUMAN_CHECKED.test(config.url ?? "")) {
      const human = takeHumanToken();
      if (human) config.headers["X-Turnstile-Token"] = human;
    }
    // One idempotency key per admin action, so a double click or a network retry can't do it twice.
    // A danger-code retry sends a fresh key (the first attempt was refused, so nothing happened).
    const method = (config.method ?? "get").toLowerCase();
    if (config.headers && method !== "get" && !config.headers["Idempotency-Key"]) {
      config.headers["Idempotency-Key"] = (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`);
    }
    return config;
  },
  (error) => Promise.reject(error)
);

const DANGER_CODES = new Set(["danger_code_required", "danger_code_invalid", "danger_code_setup_required"]);

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const url: string = error.config?.url ?? "";
    const code: string | undefined = error.response?.data?.code;
    // Destructive action: ask for the danger code + reason, then retry the same request.
    if (error.config && code && DANGER_CODES.has(code)) {
      const answer = await askForDangerCode({
        action: describeAction(error.config.method ?? "post", url),
        error: code === "danger_code_invalid" ? error.response.data.error : undefined,
        setupRequired: code === "danger_code_setup_required",
      });
      if (answer) {
        return api.request({
          ...error.config,
          headers: {
            ...error.config.headers,
            "Idempotency-Key": globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`,
            "X-Danger-Code": answer.code,
            // Headers are Latin-1 only; the API decodes this.
            "X-Danger-Reason": encodeURIComponent(answer.reason),
          },
        });
      }
      error.message = code === "danger_code_setup_required"
        ? "Set your danger code on the Security page first."
        : "Cancelled — this action needs your danger code and a reason.";
      error.response.data = { ...error.response.data, error: error.message };
      return Promise.reject(error);
    }
    // A wrong password or code on the sign-in / invitation pages is shown
    // in place; only an expired session elsewhere sends you to sign in.
    const isAuthCall = url.includes("/admin/auth/login") || url.includes("/admin/invitations/")
      || url.includes("/admin/auth/danger-code");
    if (error.response?.status === 401 && !isAuthCall) {
      localStorage.removeItem("bukkapay_token");
      const base = import.meta.env.BASE_URL ?? "/";
      window.location.href = base.endsWith("/") ? `${base}login` : `${base}/login`;
    }
    if (!error.response) {
      error.message = "Network error — could not reach the server. Please try again.";
    } else if (typeof error.response.data?.error === "string") {
      // Pages toast `e.message`: show the server's explanation, not "Request failed with status code 403".
      error.message = error.response.data.error;
    } else if (error.response.status >= 500) {
      error.message = "Something went wrong on our side. Please try again.";
    }
    return Promise.reject(error);
  }
);
