// Content-Security-Policy: scripts only from us (+ the sign-in providers), data only to our API, no framing.
const API = (process.env.NEXT_PUBLIC_API_URL || "https://api.bukkapay.com").replace(/\/$/, "")
const DEV = process.env.NODE_ENV !== "production"
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline' https://accounts.google.com https://appleid.cdn-apple.com https://challenges.cloudflare.com${DEV ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://accounts.google.com",
  "font-src 'self' data: https://fonts.gstatic.com",
  "img-src 'self' data: blob: https:",
  `connect-src 'self' ${API} https://accounts.google.com https://appleid.apple.com${DEV ? " ws: http://localhost:*" : ""}`,
  "frame-src https://accounts.google.com https://appleid.apple.com https://challenges.cloudflare.com",
  "frame-ancestors 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self' https://appleid.apple.com",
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
        { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
        { key: "Content-Security-Policy", value: CSP },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        // geolocation for our own pages only: cash agents set their shop's location ("Use my location").
        { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(self)" },
      ],
    }]
  },
}
export default nextConfig
