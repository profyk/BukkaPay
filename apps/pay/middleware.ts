import { NextResponse, type NextRequest } from "next/server";

/**
 * A fresh nonce per request: only our own scripts can run on a payment page,
 * so an injected script can't read what a payer types or redirect them.
 * Network access is limited to the BukkaPay API; navigation to the bank
 * (Stitch) happens by full-page redirect, which CSP doesn't need to allow.
 */
const API = process.env.NEXT_PUBLIC_API_URL || "https://api.bukkapay.com";

// Identity verification (/verify/…) runs Smile ID's Web SDK: its script (loaded by our nonce'd code, so
// 'strict-dynamic' admits it), its API, the camera stream and on-device face checks. Only that page gets these.
const SMILE = "https://*.usesmileid.com https://*.smileidentity.com";

export function middleware(request: NextRequest) {
  const nonce = btoa(crypto.randomUUID());
  const dev = process.env.NODE_ENV !== "production";
  const verify = request.nextUrl.pathname.startsWith("/verify/");
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${verify ? " 'wasm-unsafe-eval'" : ""}${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    `img-src 'self' data: https:${verify ? " blob:" : ""}`,
    `font-src 'self'${verify ? ` data: ${SMILE}` : ""}`,
    `connect-src 'self' ${API}${verify ? ` ${SMILE}` : ""}`,
    ...(verify ? ["media-src 'self' blob: mediastream:", "worker-src 'self' blob:"] : []),
    "frame-ancestors 'none'",
    verify ? `frame-src ${SMILE}` : "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "upgrade-insecure-requests",
  ].join("; ");

  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [{ source: "/((?!_next/static|_next/image|icon.png|apple-icon.png).*)" }],
};
