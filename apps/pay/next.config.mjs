/** @type {import('next').NextConfig} */
// Static security headers. The Content-Security-Policy is per request (with
// a nonce) and set in middleware.ts.
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [{
      source: "/(.*)",
      headers: [
        { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        // Link IDs live in the URL: never send them to another site.
        { key: "Referrer-Policy", value: "no-referrer" },
        { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()" },
        { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
        { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
        // Payment pages are private: keep them out of search engines and caches.
        { key: "X-Robots-Tag", value: "noindex, nofollow, noarchive" },
        { key: "Cache-Control", value: "no-store" },
      ],
    }, {
      // Identity verification needs the camera (Smile ID's selfie with liveness and document capture).
      source: "/verify/:path*",
      headers: [
        { key: "Permissions-Policy", value: "camera=(self \"https://*.usesmileid.com\" \"https://*.smileidentity.com\"), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()" },
      ],
    }]
  },
}
export default nextConfig
