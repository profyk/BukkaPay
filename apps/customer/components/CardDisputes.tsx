/**
 * Settled card payments and disputes, on the card screen. A customer disputes a payment they don't recognise, didn't
 * receive, were charged twice for…; BukkaPay raises it with the card network and credits the card if it's won.
 * An open dispute can be withdrawn (for example when the merchant refunds directly).
 */
import { useState } from "react";
import { ActivityIndicator, Modal, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchCardPayments, openCardDispute, withdrawCardDispute, type CardPayment } from "../lib/api";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";
const REASON: Record<string, string> = {
  not_recognised: "I don't recognise this payment", not_received: "I paid but didn't receive it",
  duplicate: "I was charged twice", wrong_amount: "The amount is wrong",
  cancelled_subscription: "I cancelled this subscription", other: "Something else",
};
const STATUS: Record<string, { label: string; color: string }> = {
  opened: { label: "Dispute opened", color: "#D97706" }, submitted: { label: "With the card network", color: "#2563EB" },
  won: { label: "Won — refunded to your card", color: "#16A34A" }, lost: { label: "Not upheld", color: "#DC2626" },
  withdrawn: { label: "You withdrew it", color: "#64748B" },
};

export default function CardDisputes({ cardId }: { cardId: string }) {
  const { colors } = useTheme();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["card-payments", cardId], queryFn: () => fetchCardPayments(cardId) });
  const [target, setTarget] = useState<CardPayment | null>(null);
  const [reason, setReason] = useState("");
  const [details, setDetails] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true); setMsg(null);
    try { await fn(); setMsg({ text: ok }); setTarget(null); qc.invalidateQueries({ queryKey: ["card-payments", cardId] }); }
    catch (e: any) { setMsg({ text: e?.message || "That didn't work. Try again.", error: true }); }
    finally { setBusy(false); }
  };

  return (
    <View style={{ gap: 8 }}>
      <Text style={[styles.title, { color: colors.text }]}>Settled payments</Text>
      <Text style={{ color: colors.textMuted, fontSize: 12 }}>Something wrong with a payment? Dispute it and we'll take it up with the card network.</Text>
      {msg && <Text style={{ color: msg.error ? "#DC2626" : "#16A34A" }}>{msg.text}</Text>}
      {q.isLoading ? <ActivityIndicator color={PRIMARY} /> : (q.data ?? []).length === 0 ? (
        <Text style={{ color: colors.textMuted }}>No settled card payments yet.</Text>
      ) : (q.data ?? []).map((p) => {
        const st = p.dispute ? STATUS[p.dispute.status] : null;
        return (
          <View key={p.clearingId} style={[styles.row, { borderColor: colors.border }]}>
            <View style={{ flex: 1 }}>
              <Text style={{ color: colors.text, fontWeight: "600" }}>{p.merchantName || "Card payment"}</Text>
              <Text style={{ color: colors.textMuted, fontSize: 12 }}>{new Date(p.createdAt).toLocaleString("en-ZA")}</Text>
              {st && <Text style={{ color: st.color, fontSize: 12, fontWeight: "700", marginTop: 2 }}>{st.label}</Text>}
            </View>
            <View style={{ alignItems: "flex-end", gap: 6 }}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>-{getCurrency(p.currency as any).symbol}{Number(p.amount).toFixed(2)}</Text>
              {!p.dispute || p.dispute.status === "withdrawn" ? (
                <TouchableOpacity onPress={() => { setTarget(p); setReason(""); setDetails(""); setMsg(null); }} accessibilityRole="button"
                  accessibilityLabel={`Dispute ${p.merchantName || "card payment"}`}>
                  <Text style={{ color: PRIMARY, fontWeight: "700" }}>Dispute</Text>
                </TouchableOpacity>
              ) : p.dispute.status === "opened" ? (
                <TouchableOpacity disabled={busy} accessibilityRole="button"
                  onPress={() => act(() => withdrawCardDispute(cardId, p.dispute!.id), "Dispute withdrawn.")}>
                  <Text style={{ color: "#DC2626", fontWeight: "700" }}>Withdraw</Text>
                </TouchableOpacity>
              ) : null}
            </View>
          </View>
        );
      })}

      <Modal visible={!!target} transparent animationType="fade" onRequestClose={() => setTarget(null)}>
        <View style={styles.backdrop}>
          <View style={[styles.sheet, { backgroundColor: colors.card }]}>
            <Text style={[styles.title, { color: colors.text }]}>Dispute {target?.merchantName || "this payment"}</Text>
            <Text style={{ color: colors.textMuted }}>What happened?</Text>
            {(target?.disputeReasons ?? Object.keys(REASON)).map((r) => (
              <TouchableOpacity key={r} onPress={() => setReason(r)} accessibilityRole="radio" accessibilityState={{ checked: reason === r }}
                style={[styles.option, { borderColor: reason === r ? PRIMARY : colors.border }]}>
                <View style={[styles.radio, { borderColor: reason === r ? PRIMARY : colors.border }]}>
                  {reason === r && <View style={styles.radioDot} />}
                </View>
                <Text style={{ color: colors.text, flex: 1 }}>{REASON[r] ?? r}</Text>
              </TouchableOpacity>
            ))}
            <TextInput value={details} onChangeText={setDetails} multiline maxLength={2000} placeholder="Anything that helps (optional)"
              placeholderTextColor={colors.textMuted} style={[styles.input, { color: colors.text, borderColor: colors.border }]}
              accessibilityLabel="Dispute details" />
            <View style={{ flexDirection: "row", gap: 10 }}>
              <TouchableOpacity onPress={() => setTarget(null)} style={[styles.btn, { backgroundColor: colors.surface }]}>
                <Text style={{ color: colors.text, fontWeight: "700" }}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity disabled={!reason || busy} style={[styles.btn, { backgroundColor: PRIMARY, opacity: !reason || busy ? 0.5 : 1 }]}
                onPress={() => target && act(() => openCardDispute(cardId, target.clearingId, reason, details.trim()),
                  "Dispute opened. We'll update you as it progresses.")}>
                <Text style={{ color: "#fff", fontWeight: "700" }}>{busy ? "Sending…" : "Open dispute"}</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 16, fontWeight: "700" },
  row: { flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 12, borderBottomWidth: StyleSheet.hairlineWidth },
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.45)", justifyContent: "center", padding: 20 },
  sheet: { borderRadius: 18, padding: 18, gap: 10 },
  option: { flexDirection: "row", alignItems: "center", gap: 10, borderWidth: 1, borderRadius: 12, padding: 12 },
  radio: { width: 18, height: 18, borderRadius: 9, borderWidth: 2, alignItems: "center", justifyContent: "center" },
  radioDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: PRIMARY },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, minHeight: 70, textAlignVertical: "top" },
  btn: { flex: 1, alignItems: "center", paddingVertical: 14, borderRadius: 12 },
});
