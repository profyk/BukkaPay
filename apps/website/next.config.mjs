// Content-Security-Policy: scripts only from us (+ the sign-in providers), data only to our API, no framing.
const API = (process.env.NEXT_PUBLIC_API_URL || "https://api.bukkapay.com").replace(/\/$/, "")
const DEV = process.env.NODE_ENV !== "production"
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${DEV ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  "font-src 'self' data: https://fonts.gstatic.com",
  "img-src 'self' data: blob: https:",
  `connect-src 'self' ${API}${DEV ? " ws: http://localhost:*" : ""}`,
  "frame-ancestors 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ")

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Paths used by the previous site, kept working after the switch.
  async redirects() {
    return [
      ["/privacy", "/legal/privacy-policy"], ["/privacy-policy", "/legal/privacy-policy"],
      ["/terms", "/legal/terms"], ["/terms-and-conditions", "/legal/terms"],
      ["/cookies", "/legal/cookies"], ["/cookie-policy", "/legal/cookies"],
      ["/business", "/merchants"], ["/features", "/how-it-works"], ["/waitlist", "https://app.bukkapay.com/signup"],
      ["/login", "https://app.bukkapay.com"], ["/signup", "https://app.bukkapay.com/signup"], ["/merchant", "https://merchant.bukkapay.com"],
    ].map(([source, destination]) => ({ source, destination, permanent: false }))
  },
  async headers() {
    return [{
      source: "/(.*)",
      headers: [
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Content-Security-Policy", value: CSP },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
        { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=()" },
      ],
    }]
  },
}
export default nextConfig
