# BukkaPay Visa card art (for Rain)

Rain issues the cards; the artwork is configured on Rain's side and approved by
Visa before launch. Send Rain this brief and the files below so the physical and
virtual cards match the card customers see in the BukkaPay app
(`apps/customer/components/WalletCard.tsx`).

## Design

| Element | Spec |
|---|---|
| Background | Solid BukkaPay navy `#001A72` (frozen state in-app: `#1E2A4A`, app only) |
| Watermark | BukkaPay round "B" logo, large, bottom-right, ~10–15 % opacity, bleeding off the edge |
| Logo | BukkaPay round logo top-left (≈ 8 mm), wordmark "BukkaPay" in white, semi-bold, beside it |
| Network mark | Visa brand mark per Visa's card-design rules (Rain/Visa supply the approved artwork and position) |
| Text | White `#FFFFFF`; cardholder name and last four digits in the positions Rain's template requires |
| Physical card | Contactless symbol (Visa rules), EMV chip, flat print (no embossing), matte finish |
| Virtual card | Same art as the physical card, landscape 1536 × 969 px PNG |

## Files

- `assets/brand/bukkapay-logo-round-1024.png` – round logo (front, top-left, and watermark)
- `assets/brand/bukkapay-icon-1024.png` – app icon (card carrier / packaging)
- Vector source: export from `assets/brand/bukkapay-icon-source.png` at print resolution (300 dpi, CMYK)
  or ask the designer for the SVG; Rain's printer needs vector or ≥ 300 dpi.

## Programme settings to request from Rain

- Card product: USD Visa debit (prepaid), virtual + physical, contactless enabled on physical
- Controls exposed to BukkaPay (already in the app): freeze/unfreeze, online on/off,
  international on/off, ATM on/off, contactless on/off, monthly USD spending limit
- Card details shown in-app through Rain's PCI-compliant reveal (PAN/CVV never stored by BukkaPay)
- Phone wallets (Apple Pay / Google Pay): needs Rain push-provisioning support plus Apple's
  and Google's approval for the BukkaPay app before "Add to Apple Pay / Google Pay" can return
