# BukkaPay POS Developer Portal

For approved merchant integration teams and POS technology partners (not the admin dashboard).
Next.js app; talks only to the BukkaPay API (production and, when configured, the sandbox).

| Env var | Meaning |
|---|---|
| `NEXT_PUBLIC_API_URL` | Production API, default `https://api.bukkapay.com` |
| `NEXT_PUBLIC_SANDBOX_API_URL` | Sandbox API (separate deployment, test keys). Unset → the sandbox switch and simulator are disabled |
| `NEXT_PUBLIC_MERCHANT_URL` | Merchant dashboard, default `https://merchant.bukkapay.com` |
| `NEXT_PUBLIC_SANDBOX_APP_URL` | Sandbox customer app, default `https://sandbox.bukkapay.com` (simulator "pay here" link) |

The portal's origin must be in each API's `ALLOWED_ORIGINS` (CORS).

Sign-in: BukkaPay Business accounts (owner, or staff with the owner/admin/manager role). Organisations = BukkaPay
businesses. Pages: Overview (production access request), Credentials (pos:* keys, rotate, revoke), Webhooks
(endpoints, signing secret, delivery history, replay), Activity (request logs), POS simulator (sandbox only),
Stores & tills, Team, Docs (`/docs`, public). Sandbox only: sign-up (`/signup`), create and instantly verify a test
business. See `docs/sandbox.md`.

```
npm ci && npm run dev    # http://localhost:3005
```
