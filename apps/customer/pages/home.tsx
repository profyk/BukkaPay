import { useQuery } from "@tanstack/react-query";
import { useRouter } from "expo-router";
import { useState, useEffect } from "react";
import { View, Text, TouchableOpacity, ScrollView, StyleSheet } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import WalletCard from "../components/WalletCard";
import TransactionList from "../components/TransactionList";
import ActionButtons from "../components/ActionButtons";
import AppBar from "../components/AppBar";
import PushPrompt from "../components/PushPrompt";
import PhoneCodeModal from "../components/PhoneCodeModal";
import ContactChangeModal from "../components/ContactChangeModal";
import DualWalletHeader from "../components/DualWalletHeader";
import { fetchCards, fetchTransactions } from "../lib/api";
import { mapCardFromAPI, mapTransactionFromAPI } from "../lib/mappers";
import { authEvents, getCurrentUser, refreshCurrentUser } from "../lib/auth";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";

export default function Home() {
  const { colors } = useTheme();
  const router = useRouter();
  const [userName, setUserName] = useState("");
  // Unconfirmed mobile number: nobody can pay this account by number until it is confirmed.
  const [phone, setPhone] = useState<{ number: string | null; verified: boolean } | null>(null);
  const [confirmingPhone, setConfirmingPhone] = useState(false);
  const [hasPassword, setHasPassword] = useState<boolean | undefined>(undefined);

  useEffect(() => {
    const load = async () => {
      const user = await getCurrentUser();
      if (user) {
        setUserName(user.name);
        setPhone({ number: user.phone ?? null, verified: !!user.phoneVerified });
        setHasPassword((user as any).hasPassword);
      }
    };
    load();
    refreshCurrentUser().catch(() => {});  // saved locally; the listener below picks it up
    authEvents.on("authStateChanged", load);
    return () => { authEvents.off("authStateChanged", load); };
  }, []);

  const { data: cards, isLoading: cardsLoading, refetch: refetchCards } = useQuery({
    queryKey: ["cards"],
    queryFn: fetchCards,
  });

  const { data: transactions, isLoading: txLoading, isError: txError, refetch: refetchTx } = useQuery({
    queryKey: ["transactions", 5],
    queryFn: () => fetchTransactions(5),
  });

  // Wallet switcher: one chip per currency (ZAR, BWP, USD…); balances are never mixed.
  const [currency, setCurrency] = useState<string | null>(null);
  const currencies: string[] = Array.from(new Set<string>((cards || []).map((c: any) => String(c.currency))));
  const defaultWallet = (cards || []).find((c: any) => c.isDefault) || (cards || [])[0];
  const shown = (currency && (cards || []).find((c: any) => c.currency === currency)) || defaultWallet;
  const mainCard = shown ? mapCardFromAPI(shown) : null;
  const mappedTransactions = transactions?.map(mapTransactionFromAPI) || [];
  // IB (USD) + LB (local) customers get the dual-wallet header instead of one card.
  const dual = (cards || []).some((c: any) => c.walletType === "local_sub") && (cards || []).some((c: any) => c.walletType === "core_usd");

  return (
    <View style={[styles.outerContainer, { backgroundColor: colors.background }]}>
      <AppBar />
      <PhoneCodeModal
        visible={confirmingPhone && !!phone?.number}
        phone={phone?.number}
        laterLabel="Not now"
        onLater={() => setConfirmingPhone(false)}
        onVerified={() => setConfirmingPhone(false)}
      />
      {/* No number yet: adding one goes through the change flow (code to the email + to the new number). */}
      <ContactChangeModal
        visible={confirmingPhone && !phone?.number}
        kind="phone"
        hasCurrent={false}
        usePin={hasPassword === false}
        onClose={() => setConfirmingPhone(false)}
        onChanged={() => setConfirmingPhone(false)}
      />
      <ScrollView style={[styles.container, { backgroundColor: colors.background }]} contentContainerStyle={styles.contentContainer}>
        <View style={styles.section}>
        {cardsLoading && <View style={[styles.skeleton, { backgroundColor: colors.surface }]} />}
        {dual && <DualWalletHeader />}
        {!dual && currencies.length > 1 && (
          <View style={[styles.switcher, { backgroundColor: colors.surface }]} accessibilityRole="tablist">
            {currencies.map((c) => {
              const on = (mainCard?.currency ?? "") === c;
              return (
                <TouchableOpacity key={c} onPress={() => setCurrency(c)} accessibilityRole="tab" accessibilityState={{ selected: on }}
                  style={[styles.switchChip, on && { backgroundColor: "#1A1A2E" }]}>
                  <Text style={{ color: on ? "#FFFFFF" : colors.textSecondary, fontWeight: "700" }}>{c}</Text>
                </TouchableOpacity>
              );
            })}
          </View>
        )}
        {!dual && mainCard && (
          <WalletCard
            title={mainCard.title}
            cardNumber={mainCard.issuedCard?.last4 ? mainCard.cardNumber : ""}
            expiryDate={mainCard.issuedCard?.last4 ? mainCard.expiryDate : null}
            cardStatus={mainCard.issuedCard?.status ?? null}
            balance={mainCard.balance}
            currency={getCurrency(mainCard.currency).symbol}
          />
        )}
        {!cardsLoading && !mainCard && (
          <View style={styles.emptyState}>
            <Text style={[styles.emptyText, { color: colors.textSecondary }]}>We couldn't load your wallet.</Text>
            <TouchableOpacity style={styles.seedButton} onPress={() => refetchCards()}>
              <Ionicons name="refresh" size={18} color="#FFFFFF" />
              <Text style={styles.seedButtonText}>Try again</Text>
            </TouchableOpacity>
          </View>
        )}
        {phone && !phone.verified && (
          <TouchableOpacity onPress={() => setConfirmingPhone(true)} accessibilityRole="button"
            style={[styles.phoneBanner, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <Ionicons name="phone-portrait-outline" size={22} color="#7C3AED" />
            <View style={{ flex: 1 }}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>{phone.number ? "Confirm your mobile number" : "Add your mobile number"}</Text>
              <Text style={{ color: colors.textSecondary, fontSize: 12, marginTop: 2 }}>
                So friends can pay you by your number. We'll text you a code.
              </Text>
            </View>
            <Ionicons name="chevron-forward" size={18} color={colors.textSecondary} />
          </TouchableOpacity>
        )}
        {mainCard && <PushPrompt />}
      </View>

      <View style={styles.section}>
        <Text style={[styles.sectionTitle, { color: colors.text }]}>Quick Actions</Text>
        <ActionButtons />
      </View>

      <View style={styles.section}>
        <View style={styles.sectionHeader}>
          <Text style={[styles.sectionTitle, { color: colors.text }]}>Recent Activity</Text>
          <TouchableOpacity onPress={() => router.push("/(screens)/activity" as any)} accessibilityRole="link"
            accessibilityLabel="See all activity" hitSlop={{ top: 10, bottom: 10, left: 10, right: 10 }}>
            <Text style={[styles.seeAllText, { color: colors.primary }]}>See all</Text>
          </TouchableOpacity>
        </View>
        {txLoading && (
          <View>
            {[1, 2, 3].map(i => <View key={i} style={[styles.txSkeleton, { backgroundColor: colors.surface }]} />)}
          </View>
        )}
        {!txLoading && mappedTransactions.length > 0 && <TransactionList transactions={mappedTransactions} />}
        {!txLoading && txError && (
          <TouchableOpacity onPress={() => refetchTx()} accessibilityRole="button">
            <Text style={[styles.noTransactions, { color: colors.textSecondary }]}>Couldn't load your activity. Tap to try again.</Text>
          </TouchableOpacity>
        )}
        {!txLoading && !txError && mappedTransactions.length === 0 && (
          <Text style={[styles.noTransactions, { color: colors.textSecondary }]}>No transactions yet. Add money to get started.</Text>
        )}
      </View>

    </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  phoneBanner: { flexDirection: "row", alignItems: "center", gap: 12, padding: 14, borderRadius: 16, borderWidth: 1, marginTop: 12 },
  switcher: { flexDirection: "row", borderRadius: 999, padding: 4, marginBottom: 12, gap: 4 },
  switchChip: { flex: 1, alignItems: "center", paddingVertical: 8, borderRadius: 999 },
  outerContainer: {
    flex: 1,
    backgroundColor: "#FFFFFF",
  },
  container: {
    flex: 1,
    backgroundColor: "#FFFFFF",
  },
  contentContainer: {
    paddingHorizontal: 24,
    paddingTop: 16,
    paddingBottom: 100,
  },
  section: {
    marginBottom: 32,
  },
  skeleton: {
    height: 192,
    borderRadius: 16,
    backgroundColor: "#F8F9FA",
  },
  emptyState: {
    alignItems: "center",
    paddingVertical: 48,
  },
  emptyText: {
    color: "#6B7280",
    marginBottom: 16,
  },
  seedButton: {
    flexDirection: "row",
    alignItems: "center",
    backgroundColor: "#7C3AED",
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 12,
    gap: 8,
  },
  disabledButton: {
    opacity: 0.5,
  },
  seedButtonText: {
    color: "#FFFFFF",
    fontWeight: "600",
  },
  sectionTitle: {
    fontSize: 18,
    fontWeight: "700",
    color: "#1A1A2E",
    marginBottom: 16,
  },
  sectionHeader: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "flex-end",
    marginBottom: 16,
  },
  seeAllText: {
    fontSize: 14,
    color: "#7C3AED",
    fontWeight: "500",
  },
  txSkeleton: {
    height: 64,
    borderRadius: 12,
    backgroundColor: "#F8F9FA",
    marginBottom: 8,
  },
  noTransactions: {
    textAlign: "center",
    paddingVertical: 32,
    color: "#6B7280",
    fontSize: 14,
  },
});
