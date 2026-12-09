/** My purchases: marketplace orders and receipts, with what was delivered. */
import { useState } from "react";
import { ActivityIndicator, Linking, RefreshControl, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { cancelRefundRequest, money, myOrders, requestRefund, type Order } from "../lib/commerce";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";
const STATUS: Record<string, { label: string; color: string }> = {
  paid: { label: "Paid", color: "#16A34A" }, refunded: { label: "Refunded", color: "#2563EB" }, failed: { label: "Failed", color: "#DC2626" },
};
const KIND: Record<string, string> = { purchase: "Purchase", subscription_start: "Subscription", subscription_renewal: "Renewal" };

export default function MarketplaceOrders() {
  const router = useRouter();
  const { colors } = useTheme();
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["market-orders"], queryFn: myOrders });
  const [asking, setAsking] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState<{ text: string; error?: boolean } | null>(null);
  const ask = async (o: Order) => {
    setNote(null);
    try { await requestRefund(o.id, reason.trim()); setNote({ text: "Sent. The seller has 5 days to reply; then BukkaPay support steps in." }); setAsking(null); setReason(""); q.refetch(); }
    catch (e: any) { setNote({ text: e?.message || "Couldn't send the request.", error: true }); }
  };
  const withdraw = async (requestId: string) => {
    setNote(null);
    try { await cancelRefundRequest(requestId); setNote({ text: "Refund request withdrawn." }); q.refetch(); }
    catch (e: any) { setNote({ text: e?.message || "Couldn't withdraw the request.", error: true }); }
  };
  const REQ: Record<string, string> = {
    open: "Waiting for the seller", escalated: "With BukkaPay support", approved: "Approved — refunded to your wallet",
    declined: "Declined by the seller", cancelled: "You withdrew this request",
  };

  const row = (o: Order) => {
    const s = STATUS[o.status] ?? { label: o.status, color: colors.textMuted };
    const expanded = open === o.id;
    return (
      <TouchableOpacity key={o.id} onPress={() => setOpen(expanded ? null : o.id)} accessibilityRole="button"
        style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <View style={styles.rowTop}>
          <View style={{ flex: 1 }}>
            <Text style={[styles.name, { color: colors.text }]} numberOfLines={1}>{o.product.name}</Text>
            <Text style={{ color: colors.textMuted, fontSize: 12 }}>{KIND[o.kind] ?? o.kind} · {new Date(o.createdAt).toLocaleDateString()} · {o.reference}</Text>
          </View>
          <View style={{ alignItems: "flex-end" }}>
            <Text style={{ color: colors.text, fontWeight: "800" }}>{money(o.amount, o.currency)}</Text>
            <Text style={{ color: s.color, fontSize: 12, fontWeight: "700" }}>{s.label}</Text>
          </View>
        </View>
        {expanded && (
          <View style={[styles.detail, { borderTopColor: colors.border }]}>
            <Text style={[styles.label, { color: colors.text }]}>Delivery</Text>
            {o.delivery ? (/^https:\/\//.test(o.delivery)
              ? <TouchableOpacity onPress={() => Linking.openURL(o.delivery!)}><Text style={{ color: PRIMARY, fontWeight: "700" }}>{o.delivery}</Text></TouchableOpacity>
              : <Text selectable style={{ color: colors.text }}>{o.delivery}</Text>)
              : <Text style={{ color: colors.textMuted }}>{o.status === "refunded" ? "Refunded." : "The seller hasn't delivered yet."}</Text>}
            {o.refundPolicy && <><Text style={[styles.label, { color: colors.text, marginTop: 8 }]}>Refund policy</Text>
              <Text style={{ color: colors.textMuted }}>{o.refundPolicy}</Text></>}
            {o.refundRequest && (
              <View style={[styles.reqBox, { borderColor: colors.border }]}>
                <Text style={[styles.label, { color: colors.text }]}>Refund request</Text>
                <Text style={{ color: colors.textMuted }}>{REQ[o.refundRequest.status] ?? o.refundRequest.status}
                  {o.refundRequest.response ? ` — "${o.refundRequest.response}"` : ""}</Text>
                {["open", "escalated"].includes(o.refundRequest.status) && (
                  <TouchableOpacity onPress={() => withdraw(o.refundRequest!.id)} accessibilityRole="button">
                    <Text style={{ color: "#DC2626", fontWeight: "700", marginTop: 6 }}>Withdraw request</Text>
                  </TouchableOpacity>
                )}
              </View>
            )}
            {o.status === "paid" && !(o.refundRequest && ["open", "escalated"].includes(o.refundRequest.status)) && (asking === o.id ? (
              <View style={{ marginTop: 8, gap: 6 }}>
                <TextInput value={reason} onChangeText={setReason} placeholder="Why do you want a refund?" placeholderTextColor={colors.textMuted}
                  multiline style={[styles.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="Refund reason" />
                <View style={{ flexDirection: "row", gap: 10 }}>
                  <TouchableOpacity style={styles.btn} disabled={reason.trim().length < 10} onPress={() => ask(o)}><Text style={styles.btnText}>Send request</Text></TouchableOpacity>
                  <TouchableOpacity onPress={() => setAsking(null)} style={{ justifyContent: "center" }}><Text style={{ color: colors.textMuted }}>Cancel</Text></TouchableOpacity>
                </View>
              </View>
            ) : (
              <TouchableOpacity onPress={() => { setAsking(o.id); setReason(""); setNote(null); }}><Text style={{ color: PRIMARY, fontWeight: "700", marginTop: 8 }}>Request a refund</Text></TouchableOpacity>
            ))}
            {!!note && open === o.id && <Text style={{ color: note.error ? "#DC2626" : "#16A34A", marginTop: 6 }}>{note.text}</Text>}
            {o.subscriptionId && (
              <TouchableOpacity onPress={() => router.push("/(screens)/subscriptions" as any)}><Text style={{ color: PRIMARY, fontWeight: "700", marginTop: 8 }}>Manage subscription</Text></TouchableOpacity>
            )}
          </View>
        )}
      </TouchableOpacity>
    );
  };

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={[styles.header, { borderBottomColor: colors.border }]}>
        <TouchableOpacity onPress={() => router.back()} style={styles.iconBtn} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color={colors.text} /></TouchableOpacity>
        <Text style={[styles.title, { color: colors.text }]}>My purchases</Text>
        <View style={{ width: 40 }} />
      </View>
      <ScrollView contentContainerStyle={styles.content} refreshControl={<RefreshControl refreshing={q.isRefetching} onRefresh={() => q.refetch()} tintColor={PRIMARY} />}>
        {q.isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 50 }} /> :
         (q.data ?? []).length === 0 ? (
          <View style={styles.empty}><Ionicons name="bag-outline" size={40} color={colors.textMuted} />
            <Text style={{ color: colors.textMuted, textAlign: "center" }}>No purchases yet.</Text>
            <TouchableOpacity style={styles.btn} onPress={() => router.push("/(screens)/marketplace" as any)}><Text style={styles.btnText}>Browse the marketplace</Text></TouchableOpacity>
          </View>) : (q.data ?? []).map(row)}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  reqBox: { marginTop: 8, padding: 10, borderRadius: 10, borderWidth: 1, gap: 2 },
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 12, paddingTop: 56, paddingBottom: 12, borderBottomWidth: 1 },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 18, fontWeight: "700" },
  content: { padding: 16, paddingBottom: 48, gap: 10 },
  card: { borderWidth: 1, borderRadius: 16, padding: 14 },
  rowTop: { flexDirection: "row", gap: 12, alignItems: "center" },
  name: { fontSize: 15, fontWeight: "700" },
  detail: { borderTopWidth: 1, marginTop: 12, paddingTop: 10, gap: 2 },
  label: { fontWeight: "800", fontSize: 13 },
  empty: { alignItems: "center", gap: 12, marginTop: 50 },
  btn: { backgroundColor: PRIMARY, borderRadius: 12, paddingHorizontal: 18, paddingVertical: 11 },
  input: { borderWidth: 1, borderRadius: 12, padding: 10, minHeight: 60, textAlignVertical: "top" },
  btnText: { color: "#fff", fontWeight: "700" },
});
