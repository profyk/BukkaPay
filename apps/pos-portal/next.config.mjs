// Content-Security-Policy: scripts only from us, data only to the production and sandbox APIs, no framing.
const API = (process.env.NEXT_PUBLIC_API_URL || "https://api.bukkapay.com").replace(/\/$/, "")
const SANDBOX = (process.env.NEXT_PUBLIC_SANDBOX_API_URL || "").replace(/\/$/, "")
const DEV = process.env.NODE_ENV !== "production"
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${DEV ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  "font-src 'self' data: https://fonts.gstatic.com",
  "img-src 'self' data: blob:",
  `connect-src 'self' ${API}${SANDBOX ? ` ${SANDBOX}` : ""}${DEV ? " ws: http://localhost:*" : ""}`,
  "frame-ancestors 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ")

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [{
      source: "/(.*)",
      headers: [
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Content-Security-Policy", value: CSP },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains" },
      ],
    }]
  },
}
export default nextConfig
