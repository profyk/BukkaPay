/** Trade payments: every supplier payment and where it stands in compliance — paid, held in escrow, waiting for a
 *  document, or with the compliance officer. Nothing leaves the wallet until a payment is approved. */
import { ActivityIndicator, Alert, RefreshControl, ScrollView, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { format } from "date-fns";
import { cancelTradePayment, fetchTradePayments, shareReceipt, type TradePayment } from "../lib/trade";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";

const PRIMARY = "#7C3AED";
const STATUS: Record<TradePayment["status"], { label: string; color: string; icon: keyof typeof Ionicons.glyphMap; help: string }> = {
  pending_documents: { label: "Document needed", color: "#F59E0B", icon: "document-attach-outline", help: "Add the missing document and it goes ahead. Nothing has left your wallet." },
  pending_edd_review: { label: "Compliance review", color: "#F59E0B", icon: "hourglass-outline", help: "BukkaPay compliance is checking it. Nothing has left your wallet; it's paid automatically once approved." },
  approved: { label: "Approved", color: "#10B981", icon: "checkmark-circle-outline", help: "Approved — paying now." },
  completed: { label: "Paid", color: "#10B981", icon: "checkmark-circle", help: "Paid to the supplier." },
  held_in_escrow: { label: "In escrow", color: PRIMARY, icon: "shield-checkmark", help: "Held safely until you confirm the goods arrived." },
  released_on_milestone: { label: "Released", color: "#10B981", icon: "checkmark-done", help: "Escrow released to the supplier." },
  rejected: { label: "Declined", color: "#DC2626", icon: "close-circle", help: "Compliance declined this payment. Nothing was taken." },
  cancelled: { label: "Cancelled", color: "#6B7280", icon: "remove-circle-outline", help: "You cancelled it. Nothing was taken." },
  failed: { label: "Failed", color: "#DC2626", icon: "alert-circle", help: "It couldn't be completed (e.g. not enough money). Nothing was taken." },
};
const DOCS: Record<string, string> = { invoice: "Commercial invoice", bop_code: "Balance-of-payments category", source_of_funds: "Proof of source of funds" };

export default function TradePayments() {
  const router = useRouter();
  const { colors } = useTheme();
  const { toast } = useToast();
  const { data = [], isLoading, refetch, isRefetching } = useQuery({ queryKey: ["trade-payments"], queryFn: fetchTradePayments, refetchInterval: 30000 });
  const waiting = data.filter((t) => t.status === "pending_documents" || t.status === "pending_edd_review");

  const cancel = (t: TradePayment) => Alert.alert("Cancel this payment?", `${t.beneficiary?.name ?? "Supplier"} won't be paid. Nothing has left your wallet.`, [
    { text: "Keep it", style: "cancel" },
    { text: "Cancel payment", style: "destructive", onPress: async () => {
      try { await cancelTradePayment(t.id); refetch(); toast({ title: "Payment cancelled" }); }
      catch (e: any) { toast({ title: "Couldn't cancel", description: e.message, variant: "destructive" }); }
    } },
  ]);

  return (
    <View style={[st.container, { backgroundColor: colors.background }]}>
      <View style={[st.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => router.back()} style={st.back} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color="#fff" /></TouchableOpacity>
        <Text style={st.headerTitle}>Trade payments</Text>
        <View style={{ width: 40 }} />
      </View>
      {isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 40 }} /> : (
        <ScrollView contentContainerStyle={st.body} refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={PRIMARY} />}>
          <Text style={{ color: colors.textMuted }}>Every supplier payment is checked by BukkaPay trade compliance. Routine payments go through at once; larger ones may need a document or a short review — nothing leaves your wallet until then.</Text>
          {waiting.length > 0 && (
            <View style={[st.banner, { borderColor: "#F59E0B" }]}>
              <Ionicons name="hourglass-outline" size={20} color="#F59E0B" />
              <Text style={{ color: colors.text, flex: 1 }}>{waiting.length} payment{waiting.length > 1 ? "s" : ""} waiting</Text>
            </View>
          )}
          {data.length === 0 && <Text style={{ color: colors.textMuted, textAlign: "center", marginTop: 24 }}>No supplier payments yet.</Text>}
          {data.map((t) => {
            const s = STATUS[t.status] ?? STATUS.failed;
            const sym = getCurrency(t.currency as any).symbol;
            return (
              <View key={t.id} style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
                <View style={st.row}>
                  <Ionicons name={s.icon} size={22} color={s.color} />
                  <View style={{ flex: 1 }}>
                    <Text style={{ color: colors.text, fontWeight: "700" }}>{t.beneficiary?.name ?? "Supplier"}</Text>
                    <Text style={{ color: colors.textMuted, fontSize: 12 }}>{t.reference} · {format(new Date(t.createdAt), "d MMM yyyy")}{t.settlement === "escrow" ? " · escrow" : ""}</Text>
                  </View>
                  <View style={{ alignItems: "flex-end" }}>
                    <Text style={{ color: colors.text, fontWeight: "700" }}>{sym}{Number(t.amount).toFixed(2)}</Text>
                    <Text style={{ color: s.color, fontSize: 12, fontWeight: "700" }}>{s.label}</Text>
                  </View>
                </View>
                <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 8 }}>{t.status === "failed" && t.failureReason ? t.failureReason : s.help}</Text>
                {t.status === "pending_documents" && !!t.requiredDocuments?.length && (
                  <Text style={{ color: colors.text, fontSize: 12, marginTop: 4 }}>Needed: {t.requiredDocuments.map((d) => DOCS[d] ?? d).join(", ")}</Text>
                )}
                {t.status === "rejected" && t.reviewNote && <Text style={{ color: colors.text, fontSize: 12, marginTop: 4 }}>Reason: {t.reviewNote}</Text>}
                <View style={[st.row, { marginTop: 10, gap: 16 }]}>
                  {t.receipt && <TouchableOpacity onPress={() => shareReceipt(t.receipt!).catch((e) => toast({ title: e.message, variant: "destructive" }))}><Text style={st.link}>Receipt</Text></TouchableOpacity>}
                  {t.escrowReference && <TouchableOpacity onPress={() => router.push({ pathname: "/(screens)/escrow-detail", params: { ref: t.escrowReference } } as any)}><Text style={st.link}>View escrow</Text></TouchableOpacity>}
                  {(t.status === "pending_documents" || t.status === "pending_edd_review") && <TouchableOpacity onPress={() => cancel(t)}><Text style={[st.link, { color: "#DC2626" }]}>Cancel</Text></TouchableOpacity>}
                </View>
              </View>
            );
          })}
        </ScrollView>
      )}
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16, paddingHorizontal: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { color: "#fff", fontSize: 18, fontWeight: "700" },
  body: { padding: 16, gap: 12, paddingBottom: 48 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16 },
  row: { flexDirection: "row", alignItems: "center", gap: 12 },
  banner: { flexDirection: "row", alignItems: "center", gap: 10, borderWidth: 1, borderRadius: 14, padding: 12 },
  link: { color: PRIMARY, fontWeight: "700" },
});
