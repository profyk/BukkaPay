/**
 * Transaction slip: one of the customer's own transactions, loaded from the API by id (never sample data).
 * Share or copy the receipt, copy the reference, or open a help request about this payment.
 */
import { useState } from "react";
import { ActivityIndicator, ScrollView, Share, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import * as Clipboard from "expo-clipboard";
import { useToast } from "../hooks/use-toast";
import { fetchCards, fetchTransaction } from "../lib/api";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";

const when = (iso: string) => new Date(iso).toLocaleString("en-ZA", {
  weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});
/** A short, human reference for support conversations; the full id is in the receipt. */
export const shortRef = (id: string) => `BKP-${id.replace(/-/g, "").slice(0, 10).toUpperCase()}`;

export default function TransactionSlip() {
  const router = useRouter();
  const { toast } = useToast();
  const { colors } = useTheme();
  const { id } = useLocalSearchParams<{ id?: string }>();
  const tx = useQuery({ queryKey: ["transaction", id], queryFn: () => fetchTransaction(String(id)), enabled: !!id });
  const cards = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const [copied, setCopied] = useState(false);

  const back = () => (router.canGoBack() ? router.back() : router.replace("/(screens)/activity" as any));
  const header = (
    <View style={styles.header}>
      <TouchableOpacity onPress={back} style={styles.iconBtn} accessibilityLabel="Back">
        <Ionicons name="arrow-back" size={24} color={colors.text} />
      </TouchableOpacity>
      <Text style={[styles.headerTitle, { color: colors.text }]}>Transaction details</Text>
      <View style={styles.iconBtn} />
    </View>
  );

  if (!id || tx.isError) {
    return (
      <View style={[styles.container, { backgroundColor: colors.background }]}>
        {header}
        <View style={styles.center}>
          <Ionicons name="alert-circle-outline" size={40} color={colors.textMuted} />
          <Text style={[styles.muted, { color: colors.textMuted }]}>{(tx.error as Error)?.message ?? "No transaction selected."}</Text>
          <TouchableOpacity style={styles.primaryBtn} onPress={() => router.replace("/(screens)/activity" as any)}>
            <Text style={styles.primaryText}>Go to activity</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }
  if (tx.isLoading || !tx.data) {
    return <View style={[styles.container, { backgroundColor: colors.background }]}>{header}<ActivityIndicator style={{ marginTop: 48 }} color={PRIMARY} /></View>;
  }

  const t = tx.data;
  const incoming = t.direction === "in";
  const sym = t.currency ? getCurrency(t.currency as any).symbol : "";
  const amount = `${incoming ? "+" : "−"}${sym}${Number(t.amount).toLocaleString("en-ZA", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const wallet = (cards.data ?? []).find((c: any) => c.id === t.cardId);
  const ref = shortRef(t.id);
  const rows: [string, string][] = [
    ["Status", "Completed"],
    ["Date", when(t.createdAt)],
    ["Type", incoming ? "Money in" : "Money out"],
    ["Category", t.category ? t.category[0].toUpperCase() + t.category.slice(1) : "—"],
    ["Wallet", wallet ? `${wallet.title ?? "Wallet"} (${wallet.currency})` : t.currency ?? "—"],
    ...(t.feeAmount && Number(t.feeAmount) > 0 ? [["Fee", `${sym}${Number(t.feeAmount).toFixed(2)}`] as [string, string]] : []),
    ...(t.exchangeRate ? [["Exchange rate", t.exchangeRate] as [string, string]] : []),
    ...(t.destinationCountryCode ? [["Sent to", t.destinationCountryCode] as [string, string]] : []),
    ["Reference", ref],
  ];
  const slipText = [`BukkaPay receipt`, t.title, amount, ...rows.map(([k, v]) => `${k}: ${v}`), `Transaction ID: ${t.id}`].join("\n");

  const copy = async (text: string, what: string) => {
    try { await Clipboard.setStringAsync(text); setCopied(true); setTimeout(() => setCopied(false), 1500); toast({ title: `${what} copied` }); }
    catch { toast({ title: "Couldn't copy", variant: "destructive" }); }
  };
  const share = async () => {
    try { await Share.share({ message: slipText }); } catch { await copy(slipText, "Receipt"); }
  };
  const help = () => router.push({
    pathname: "/(screens)/help-center",
    params: { subject: `Question about ${ref}`, message: `About my transaction "${t.title}" of ${amount} on ${when(t.createdAt)} (ref ${ref}).\n\n` },
  } as any);

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      {header}
      <ScrollView contentContainerStyle={styles.content}>
        <View style={[styles.hero, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={[styles.heroIcon, { backgroundColor: incoming ? "rgba(16,185,129,0.12)" : "rgba(124,58,237,0.12)" }]}>
            <Ionicons name={incoming ? "arrow-down" : "arrow-up"} size={26} color={incoming ? colors.success : PRIMARY} />
          </View>
          <Text style={[styles.title, { color: colors.text }]} numberOfLines={2}>{t.title}</Text>
          <Text style={[styles.amount, { color: incoming ? colors.success : colors.text }]}>{amount}</Text>
          <View style={styles.badge}><Ionicons name="checkmark-circle" size={14} color="#16A34A" /><Text style={styles.badgeText}>Completed</Text></View>
        </View>

        <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          {rows.map(([k, v], i) => (
            <View key={k} style={[styles.row, i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border }]}>
              <Text style={[styles.key, { color: colors.textMuted }]}>{k}</Text>
              {k === "Reference" ? (
                <TouchableOpacity onPress={() => copy(ref, "Reference")} style={styles.refBtn} accessibilityLabel="Copy reference">
                  <Text style={[styles.val, { color: colors.text }]}>{v}</Text>
                  <Ionicons name={copied ? "checkmark" : "copy-outline"} size={16} color={PRIMARY} />
                </TouchableOpacity>
              ) : <Text style={[styles.val, { color: colors.text }]} numberOfLines={2}>{v}</Text>}
            </View>
          ))}
        </View>

        <View style={styles.actions}>
          <TouchableOpacity onPress={share} style={[styles.actionBtn, { backgroundColor: PRIMARY }]} accessibilityRole="button">
            <Ionicons name="share-social-outline" size={18} color="#fff" /><Text style={styles.actionText}>Share receipt</Text>
          </TouchableOpacity>
          <TouchableOpacity onPress={() => copy(slipText, "Receipt")} style={[styles.actionBtn, { backgroundColor: colors.surface }]} accessibilityRole="button">
            <Ionicons name="copy-outline" size={18} color={colors.text} /><Text style={[styles.actionText, { color: colors.text }]}>Copy</Text>
          </TouchableOpacity>
        </View>
        <TouchableOpacity onPress={help} style={[styles.helpBtn, { borderColor: colors.border }]} accessibilityRole="button">
          <Ionicons name="help-buoy-outline" size={18} color={colors.text} />
          <Text style={{ color: colors.text, fontWeight: "600", flex: 1 }}>Get help with this payment</Text>
          <Ionicons name="chevron-forward" size={18} color={colors.textMuted} />
        </TouchableOpacity>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 16, paddingTop: 52, paddingBottom: 12 },
  headerTitle: { fontSize: 18, fontWeight: "700" },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  content: { padding: 20, paddingBottom: 60, gap: 16 },
  center: { alignItems: "center", gap: 12, padding: 32, marginTop: 40 },
  muted: { textAlign: "center" },
  hero: { alignItems: "center", padding: 24, borderRadius: 20, borderWidth: 1, gap: 8 },
  heroIcon: { width: 56, height: 56, borderRadius: 28, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 16, fontWeight: "600", textAlign: "center" },
  amount: { fontSize: 32, fontWeight: "800" },
  badge: { flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: "rgba(22,163,74,0.1)", paddingHorizontal: 10, paddingVertical: 4, borderRadius: 999 },
  badgeText: { color: "#16A34A", fontWeight: "700", fontSize: 12 },
  card: { borderRadius: 16, borderWidth: 1, paddingHorizontal: 16 },
  row: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: 14, gap: 12 },
  key: { fontSize: 14 },
  val: { fontSize: 14, fontWeight: "600", textAlign: "right", flexShrink: 1 },
  refBtn: { flexDirection: "row", alignItems: "center", gap: 6 },
  actions: { flexDirection: "row", gap: 12 },
  actionBtn: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8, paddingVertical: 14, borderRadius: 14 },
  actionText: { color: "#fff", fontWeight: "700" },
  helpBtn: { flexDirection: "row", alignItems: "center", gap: 12, padding: 16, borderRadius: 14, borderWidth: 1 },
  primaryBtn: { backgroundColor: PRIMARY, paddingHorizontal: 20, paddingVertical: 12, borderRadius: 12 },
  primaryText: { color: "#fff", fontWeight: "700" },
});
