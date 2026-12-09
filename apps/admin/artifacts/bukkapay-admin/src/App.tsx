import { Component, type ReactNode } from "react"
import { Switch, Route, Router as WouterRouter, useLocation } from "wouter"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { Toaster } from "@/components/ui/toaster"
import { TooltipProvider } from "@/components/ui/tooltip"

class PageErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null }
  static getDerivedStateFromError(error: Error) { return { error } }
  componentDidCatch() {}
  render() {
    if (this.state.error) {
      return (
        <div className="flex flex-col items-center justify-center min-h-[60vh] gap-4 text-center px-6">
          <p className="text-4xl">⚠️</p>
          <h2 className="text-xl font-bold">Something went wrong on this page</h2>
          <p className="text-sm text-muted-foreground max-w-sm">{(this.state.error as any).message}</p>
          <div className="mt-2 flex gap-2">
            <button
              className="px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-semibold hover:bg-primary/90"
              onClick={() => this.setState({ error: null })}
            >
              Try again
            </button>
            <a href={import.meta.env.BASE_URL} className="px-4 py-2 rounded-lg border text-sm font-semibold hover:bg-muted">
              Back to dashboard
            </a>
          </div>
        </div>
      )
    }
    return this.state.error ? null : this.props.children
  }
}

import Login from "@/pages/login"
import DashboardPage from "@/pages/dashboard"
import UsersPage from "@/pages/users"
import TransactionsPage from "@/pages/transactions"
import KycPage from "@/pages/kyc"
import AuditLogsPage from "@/pages/audit-logs"
import SecurityPage from "@/pages/security"
import { DangerCodeDialog } from "@/components/DangerCodeDialog"
import { OverlayGuard } from "@/components/OverlayGuard"
import WalletsPage from "@/pages/wallets"
import WalletDetailPage from "@/pages/wallet-detail"
import UserDetailPage from "@/pages/user-detail"
import CardsPage from "@/pages/cards"
import CardDisputesPage from "@/pages/card-disputes"
import SecurityCentrePage from "@/pages/security-centre"
import FeedbackPage from "@/pages/feedback"
import WebsitePage from "@/pages/website"
import LegalPage from "@/pages/legal"
import PaymentLinksPage from "@/pages/payment-links"
import MerchantsPage from "@/pages/merchants"
import BroadcastPage from "@/pages/broadcast"
import AdminManagementPage from "@/pages/admin-management"
import InternationalTransfersPage from "@/pages/international-transfers"
import ApprovalsPage from "@/pages/approvals"
import LedgerPage from "@/pages/ledger"
import ReconciliationPage from "@/pages/reconciliation"
import CompliancePage from "@/pages/compliance"
import CrossBorderPage from "@/pages/cross-border"
import FeesLimitsPage from "@/pages/fees-limits"
import MerchantKybPage from "@/pages/merchant-kyb"
import NetworkCountriesPage from "@/pages/network-countries"
import NetworkCurrenciesPage from "@/pages/network-currencies"
import NetworkCustodiansPage from "@/pages/network-custodians"
import NetworkProvidersPage from "@/pages/network-providers"
import NetworkCorridorsPage from "@/pages/network-corridors"
import TravelOperatorsPage from "@/pages/travel-operators"
import TravelRoutesPage from "@/pages/travel-routes"
import SmsPage from "@/pages/sms"
import ContactChangesPage from "@/pages/contact-changes"
import FeaturesPage from "@/pages/features"
import MarketplaceAdminPage from "@/pages/marketplace"
import ContributionsAdminPage from "@/pages/contributions"
import SubscriptionsAdminPage from "@/pages/subscriptions"
import GlobalPayoutsAdminPage from "@/pages/global-payouts"
import DeveloperAdminPage from "@/pages/developer"
import SupportChatPage from "@/pages/support-chat"
import AcceptInvitePage from "@/pages/accept-invite"
import EnquiriesPage from "@/pages/enquiries"
import TreasuryPage from "@/pages/treasury"
import CardTopUpsPage from "@/pages/card-topups"
import FicReportsPage from "@/pages/fic-reports"
import TradeCompliancePage from "@/pages/trade-compliance"
import PosConnectAdminPage from "@/pages/pos-connect"
import BankPaymentsPage from "@/pages/bank-payments"
import RegulatoryExportsPage from "@/pages/regulatory-exports"
import PopiaRegisterPage from "@/pages/popia-register"
import StokvelsPage from "@/pages/stokvels"
import TradeEscrowsPage from "@/pages/trade-escrows"
import SafeguardingPage from "@/pages/safeguarding"
import FxDeskPage from "@/pages/fx-desk"
import RevenuePage from "@/pages/revenue"
import MerchantPlansPage from "@/pages/merchant-plans"
import AgentsPage from "@/pages/agents"
import MoneyControlsPage from "@/pages/money-controls"
import SettlementsPage from "@/pages/settlements"
import AnalyticsPage from "@/pages/analytics"
import HelpDeskPage from "@/pages/help-desk"
import OrganisationPage from "@/pages/organisation"
import ManualPage from "@/pages/manual"
import BoardPortalPage from "@/pages/board-portal"
import NotFound from "@/pages/not-found"

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 30_000,
    },
  },
})

function Router() {
  return (
    <Switch>
      <Route path="/login"          component={Login} />
      <Route path="/accept-invite"  component={AcceptInvitePage} />
      <Route path="/"               component={DashboardPage} />
      <Route path="/users/:id"      component={UserDetailPage} />
      <Route path="/users"          component={UsersPage} />
      <Route path="/transactions"   component={TransactionsPage} />
      <Route path="/kyc"            component={KycPage} />
      <Route path="/audit-logs"     component={AuditLogsPage} />
      <Route path="/security"       component={SecurityPage} />
      <Route path="/wallets/:id"    component={WalletDetailPage} />
      <Route path="/wallets"        component={WalletsPage} />
      <Route path="/cards"          component={CardsPage} />
      <Route path="/card-disputes"  component={CardDisputesPage} />
      <Route path="/security-centre" component={SecurityCentrePage} />
      <Route path="/feedback"       component={FeedbackPage} />
      <Route path="/website"        component={WebsitePage} />
      <Route path="/legal"          component={LegalPage} />
      <Route path="/payment-links"  component={PaymentLinksPage} />
      <Route path="/merchants"      component={MerchantsPage} />
      <Route path="/broadcast"         component={BroadcastPage} />
      <Route path="/admin-management"  component={AdminManagementPage} />
      <Route path="/approvals"          component={ApprovalsPage} />
      <Route path="/ledger"             component={LedgerPage} />
      <Route path="/reconciliation"     component={ReconciliationPage} />
      <Route path="/compliance"         component={CompliancePage} />
      <Route path="/cross-border"       component={CrossBorderPage} />
      <Route path="/fees"               component={FeesLimitsPage} />
      <Route path="/merchant-kyb"       component={MerchantKybPage} />
      <Route path="/network/countries"  component={NetworkCountriesPage} />
      <Route path="/network/currencies" component={NetworkCurrenciesPage} />
      <Route path="/network/custodians" component={NetworkCustodiansPage} />
      <Route path="/network/providers"  component={NetworkProvidersPage} />
      <Route path="/network/corridors"  component={NetworkCorridorsPage} />
      <Route path="/international-transfers" component={InternationalTransfersPage} />
      <Route path="/travel-operators" component={TravelOperatorsPage} />
      <Route path="/travel-routes"    component={TravelRoutesPage} />
      <Route path="/support-chat"     component={SupportChatPage} />
      <Route path="/enquiries"        component={EnquiriesPage} />
      <Route path="/treasury"         component={TreasuryPage} />
      <Route path="/card-topups"      component={CardTopUpsPage} />
      <Route path="/fic-reports"      component={FicReportsPage} />
      <Route path="/trade-compliance" component={TradeCompliancePage} />
      <Route path="/pos-connect"      component={PosConnectAdminPage} />
      <Route path="/bank-payments"    component={BankPaymentsPage} />
      <Route path="/regulatory-exports" component={RegulatoryExportsPage} />
      <Route path="/popia-register"   component={PopiaRegisterPage} />
      <Route path="/stokvels"         component={StokvelsPage} />
      <Route path="/trade-escrows"    component={TradeEscrowsPage} />
      <Route path="/safeguarding"     component={SafeguardingPage} />
      <Route path="/fx-desk"          component={FxDeskPage} />
      <Route path="/revenue"          component={RevenuePage} />
      <Route path="/merchant-plans"   component={MerchantPlansPage} />
      <Route path="/agents"           component={AgentsPage} />
      <Route path="/money-controls"   component={MoneyControlsPage} />
      <Route path="/settlements"      component={SettlementsPage} />
      <Route path="/analytics"        component={AnalyticsPage} />
      <Route path="/help-desk"        component={HelpDeskPage} />
      <Route path="/sms"              component={SmsPage} />
      <Route path="/contact-changes"  component={ContactChangesPage} />
      <Route path="/features"         component={FeaturesPage} />
      <Route path="/marketplace"      component={MarketplaceAdminPage} />
      <Route path="/contributions"    component={ContributionsAdminPage} />
      <Route path="/subscriptions"    component={SubscriptionsAdminPage} />
      <Route path="/global-payouts"   component={GlobalPayoutsAdminPage} />
      <Route path="/developer"        component={DeveloperAdminPage} />
      <Route path="/organisation"     component={OrganisationPage} />
      <Route path="/manual"           component={ManualPage} />
      <Route path="/board-portal"     component={BoardPortalPage} />
      <Route component={NotFound} />
    </Switch>
  )
}

/** A crash on one page must not blank the others: the boundary resets on every navigation. */
function RoutedErrorBoundary() {
  const [location] = useLocation()
  return <PageErrorBoundary key={location}><Router /></PageErrorBoundary>
}

function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <WouterRouter base={import.meta.env.BASE_URL.replace(/\/$/, "")}>
          <RoutedErrorBoundary />
        </WouterRouter>
        <DangerCodeDialog />
        <OverlayGuard />
        <Toaster />
      </TooltipProvider>
    </QueryClientProvider>
  )
}

export default App
