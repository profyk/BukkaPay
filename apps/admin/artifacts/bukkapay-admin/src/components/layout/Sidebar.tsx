import { useLayoutEffect, useRef } from "react"
import { Link, useLocation } from "wouter"
import {
  ArrowRightLeft,
  BadgeCheck,
  BookMarked,
  BookOpen,
  Building2,
  ChevronRight,
  Code2,
  Coins,
  CreditCard,
  FileArchive,
  FileCheck,
  FileWarning,
  Gavel,
  Globe2,
  HandCoins,
  Handshake,
  HeartHandshake,
  Inbox,
  KeyRound,
  Landmark,
  LayoutDashboard,
  LifeBuoy,
  Star,
  Link2,
  Lock,
  LogOut,
  Map as MapIcon,
  Megaphone,
  MessageSquareText,
  PiggyBank,
  PlaneTakeoff,
  PlugZap,
  Presentation,
  RefreshCcw,
  Repeat,
  Route as RouteIcon,
  Scale,
  ScanLine,
  ScrollText,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  ShoppingBag,
  Stamp,
  Store,
  ToggleRight,
  TrendingUp,
  UserCog,
  Users,
  Wallet,
  Waypoints,
} from "lucide-react"
import { cn } from "@/lib/utils"
import { useAuth } from "@/hooks/use-auth"
import { Button } from "@/components/ui/button"
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel,
  AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog"
import { useAdminMe, usePermissions } from "@/lib/permissions"
import { ROLE_LABEL } from "@/hooks/use-admins"
import { ThemeSwitch } from "@/components/layout/ThemeSwitch"

type NavItem = { href: string; label: string; icon: any; perm?: string }

const SECTIONS: { label: string; links: NavItem[] }[] = [
  {
    label: "Overview",
    links: [
      { href: "/",               label: "Dashboard",          icon: LayoutDashboard, perm: "dashboard.view" },
      { href: "/analytics",      label: "Growth & Analytics", icon: TrendingUp,      perm: "dashboard.view" },
      { href: "/approvals",      label: "Approvals",          icon: Stamp,           perm: "approvals.view" },
    ],
  },
  {
    label: "Customers & Support",
    links: [
      { href: "/users",          label: "Users",              icon: Users,           perm: "users.view" },
      { href: "/kyc",            label: "KYC Review",         icon: FileCheck,       perm: "kyc.view" },
      { href: "/help-desk",      label: "Help Desk",          icon: LifeBuoy,        perm: "support.view" },
      { href: "/feedback",       label: "Feedback & Ratings", icon: Star,            perm: "support.view" },
      { href: "/enquiries",      label: "Website Enquiries",  icon: Inbox,           perm: "support.view" },
      { href: "/contact-changes", label: "Email & Number Changes", icon: UserCog,  perm: "users.view" },
      { href: "/sms",            label: "SMS (BulkSMS)",      icon: MessageSquareText, perm: "sms.view" },
    ],
  },
  {
    label: "Money",
    links: [
      { href: "/transactions",   label: "Transactions",       icon: ArrowRightLeft,  perm: "transactions.view" },
      { href: "/wallets",        label: "Wallets",            icon: Wallet,          perm: "wallets.view" },
      { href: "/cards",          label: "Visa Cards",         icon: CreditCard,      perm: "wallets.view" },

      { href: "/card-disputes",  label: "Card Disputes",      icon: CreditCard,      perm: "wallets.restrict" },
      { href: "/payment-links",  label: "Payment Links",      icon: Link2,           perm: "transactions.view" },
      { href: "/cross-border",   label: "Cross-Border",       icon: Globe2,          perm: "transactions.view" },
      { href: "/global-payouts", label: "Global Payouts",     icon: Globe2,          perm: "transactions.view" },
      { href: "/stokvels",       label: "Stokvels",           icon: PiggyBank,       perm: "transactions.view" },
      { href: "/trade-escrows",  label: "Trade Escrow Desk",  icon: Handshake,       perm: "compliance.view" },
    ],
  },
  {
    label: "Treasury & Finance",
    links: [
      { href: "/revenue",        label: "Revenue & Pricing",  icon: TrendingUp,      perm: "fees.view" },
      { href: "/merchant-plans", label: "Merchant Plans",     icon: BadgeCheck,      perm: "fees.view" },
      { href: "/fx-desk",        label: "FX Desk",            icon: Repeat,          perm: "fees.view" },
      { href: "/settlements",    label: "Cross-Border Settlement", icon: Waypoints,  perm: "ledger.view" },
      { href: "/treasury",       label: "Treasury",           icon: Landmark,        perm: "ledger.view" },
      { href: "/safeguarding",   label: "Safeguarding",       icon: ShieldCheck,     perm: "ledger.view" },
      { href: "/card-topups",    label: "Card Top-ups & Banks", icon: CreditCard,    perm: "reconciliation.view" },
      { href: "/bank-payments",  label: "Bank Payments",      icon: Landmark,        perm: "reconciliation.view" },
      { href: "/ledger",         label: "Ledger",             icon: BookOpen,        perm: "ledger.view" },
      { href: "/reconciliation", label: "Reconciliation",     icon: Scale,           perm: "reconciliation.view" },
      { href: "/money-controls", label: "Money Controls",     icon: ShieldAlert,     perm: "ledger.view" },
    ],
  },
  {
    label: "Merchants & Agents",
    links: [
      { href: "/merchants",      label: "Merchants",          icon: Store,           perm: "merchants.view" },
      { href: "/merchant-kyb",   label: "Business Verification", icon: BadgeCheck,   perm: "merchants.view" },
      { href: "/agents",         label: "Cash Agents",        icon: HandCoins,       perm: "merchants.view" },
      { href: "/pos-connect",    label: "POS Connect",        icon: ScanLine,        perm: "merchants.view" },
      { href: "/marketplace",    label: "Marketplace",        icon: ShoppingBag,     perm: "merchants.view" },
      { href: "/subscriptions",  label: "Subscriptions",      icon: RefreshCcw,      perm: "transactions.view" },
      { href: "/contributions",  label: "Contributions",      icon: HeartHandshake,  perm: "transactions.view" },
    ],
  },
  {
    label: "Network",
    links: [
      { href: "/features",           label: "Features & Providers", icon: ToggleRight, perm: "network.view" },
      { href: "/developer",          label: "Developer Platform", icon: Code2,     perm: "webhooks.view" },
      { href: "/network/countries",  label: "Countries",      icon: MapIcon,   perm: "network.view" },
      { href: "/network/currencies", label: "Currencies",     icon: Coins,     perm: "network.view" },
      { href: "/network/custodians", label: "Custodians",     icon: Landmark,  perm: "network.view" },
      { href: "/network/providers",  label: "Providers",      icon: PlugZap,   perm: "network.view" },
      { href: "/network/corridors",  label: "Corridors & FX", icon: Waypoints, perm: "network.view" },
      { href: "/fees",               label: "Fees & Limits",  icon: Settings2, perm: "fees.view" },
    ],
  },
  {
    label: "Company",
    links: [
      { href: "/organisation",   label: "Organisation",       icon: Building2,       perm: "org.view" },
      { href: "/board-portal",   label: "Board & Investors",  icon: Presentation,    perm: "admins.manage" },
      { href: "/manual",         label: "Owner's Manual",     icon: BookMarked,      perm: "dashboard.view" },
    ],
  },
  {
    label: "Risk & Governance",
    links: [
      { href: "/compliance",       label: "Compliance",       icon: ShieldAlert, perm: "compliance.view" },
      { href: "/security-centre",  label: "Security Centre",  icon: ShieldAlert, perm: "security.view" },
      { href: "/trade-compliance", label: "Compliance Center", icon: Scale,       perm: "compliance.view" },
      { href: "/fic-reports",      label: "FIC Reports (goAML)", icon: FileWarning, perm: "compliance.view" },
      { href: "/regulatory-exports", label: "Regulatory Exports", icon: FileArchive, perm: "compliance.view" },
      { href: "/popia-register",   label: "POPIA Register",   icon: Lock,        perm: "compliance.view" },
      { href: "/audit-logs",       label: "Audit Log",        icon: ScrollText,  perm: "audit.view" },
      { href: "/admin-management", label: "Admins & Roles",   icon: ShieldCheck, perm: "admins.manage" },
      { href: "/security",         label: "My Security",      icon: KeyRound,    perm: "dashboard.view" },
    ],
  },
  {
    label: "Content & Comms",
    links: [
      { href: "/broadcast",        label: "Broadcast",        icon: Megaphone,    perm: "broadcast.send" },
      { href: "/website",          label: "Website",          icon: Globe2,       perm: "website.view" },
      { href: "/legal",            label: "Legal Documents",  icon: Gavel,        perm: "legal.view" },
    ],
  },
  {
    label: "Travel",
    links: [
      { href: "/travel-operators", label: "Airlines",         icon: PlaneTakeoff, perm: "travel.manage" },
      { href: "/travel-routes",    label: "Flight Routes",    icon: RouteIcon,    perm: "travel.manage" },
    ],
  },
]

function NavLink({ href, label, icon: Icon }: { href: string; label: string; icon: any }) {
  const [location] = useLocation()
  const isActive = location === href || (href !== "/" && location.startsWith(href + "/"))
  return (
    <Link href={href} className="block">
      <div
        className={cn(
          "flex items-center gap-3 px-3 py-2 rounded-lg text-[13px] font-medium transition-all duration-150 cursor-pointer group",
          isActive
            ? "bg-gradient-to-r from-violet-600 to-violet-500 text-white shadow-md shadow-violet-950/40"
            : "text-sidebar-foreground/65 hover:bg-white/5 hover:text-sidebar-foreground"
        )}
      >
        <Icon className={cn("w-4 h-4 shrink-0", isActive ? "text-primary-foreground" : "")} />
        <span className="flex-1">{label}</span>
        {!isActive && <ChevronRight className="w-3.5 h-3.5 opacity-0 group-hover:opacity-40 transition-opacity" />}
      </div>
    </Link>
  )
}

// Every page renders its own layout, so the sidebar is rebuilt on each navigation; its scroll position lives here
// (and in sessionStorage across reloads) so the menu stays exactly where the admin left it.
const NAV_SCROLL_KEY = "bkp_admin_nav_scroll"
let navScroll = Number(typeof sessionStorage !== "undefined" ? sessionStorage.getItem(NAV_SCROLL_KEY) : 0) || 0

export function Sidebar() {
  const navRef = useRef<HTMLElement>(null)
  // Before paint: no jump back to the top.
  useLayoutEffect(() => { if (navRef.current) navRef.current.scrollTop = navScroll }, [])
  const rememberScroll = () => {
    navScroll = navRef.current?.scrollTop ?? 0
    try { sessionStorage.setItem(NAV_SCROLL_KEY, String(navScroll)) } catch { /* private mode */ }
  }
  const { logout } = useAuth()
  const { data: me } = useAdminMe()
  const perms = usePermissions()

  return (
    <aside className="w-64 bg-sidebar border-r border-sidebar-border flex flex-col h-screen sticky top-0 shrink-0">
      {/* Brand */}
      <div className="px-5 pt-5 pb-4 border-b border-sidebar-border">
        <Link href="/">
          <div className="flex items-center gap-3 cursor-pointer">
            <img src="/icons/icon-192.png" alt="" className="w-10 h-10 rounded-xl shadow-lg shadow-violet-900/40" />
            <div className="leading-tight">
              <p className="font-display text-lg font-bold tracking-tight text-sidebar-foreground">BukkaPay</p>
              <p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-violet-300/80">Admin Console</p>
            </div>
          </div>
        </Link>
      </div>

      {/* Nav */}
      <nav ref={navRef} onScroll={rememberScroll} className="flex-1 px-3 overflow-y-auto overscroll-contain space-y-4 py-2">
        {SECTIONS.map((section) => {
          const links = section.links.filter((l) => !l.perm || perms.can(l.perm))
          if (!links.length) return null
          return (
            <div key={section.label}>
              <p className="px-3 mb-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-sidebar-foreground/35">
                {section.label}
              </p>
              <div className="space-y-0.5">
                {links.map((link) => <NavLink key={link.href} href={link.href} label={link.label} icon={link.icon} />)}
              </div>
            </div>
          )
        })}
      </nav>

      {/* Footer */}
      <div className="p-3 border-t border-sidebar-border space-y-1">
        <ThemeSwitch />
        <div className="px-3 py-2.5 rounded-xl bg-white/5 ring-1 ring-white/5 flex items-center gap-3">
          <div className="w-9 h-9 rounded-full bg-gradient-to-br from-violet-500 to-fuchsia-500 text-white text-sm font-bold flex items-center justify-center shrink-0">
            {(me?.name || me?.email || "A").trim().split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase()}
          </div>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-sidebar-foreground truncate">{me ? (me.name || me.email) : "BukkaPay Admin"}</p>
            {me?.role && (
              <p className={cn("text-xs font-medium truncate", me.role === "super_admin" ? "text-violet-300" : "text-sidebar-foreground/60")}>
                {me.role === "super_admin" ? "Owner · Super Admin" : (ROLE_LABEL[me.role] ?? me.role.replace(/_/g, " "))}
                {me.mfaEnabled === false && " · MFA off"}
              </p>
            )}
          </div>
        </div>

        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button
              variant="ghost"
              className="w-full justify-start text-sidebar-foreground/60 hover:bg-rose-500/10 hover:text-rose-300 transition-colors text-sm"
            >
              <LogOut className="w-4 h-4 mr-3" />
              Sign Out
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Sign out of BukkaPay Admin?</AlertDialogTitle>
              <AlertDialogDescription>
                You will be redirected to the login page.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Cancel</AlertDialogCancel>
              <AlertDialogAction onClick={logout} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
                Sign Out
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </aside>
  )
}
