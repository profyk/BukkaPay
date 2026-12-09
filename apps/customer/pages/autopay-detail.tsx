/** One autopay: next date, history, and pause / resume / skip / change amount / cancel. */
import { useState } from "react";
import { ActivityIndicator, Alert, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { autopayAction, editAutopay, fetchAutopay } from "../lib/autopays";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import PinPrompt from "../components/PinPrompt";
import { AUTOPAY_STATUS } from "./autopays";

const PRIMARY = "#7C3AED";
const RUN: Record<string, string> = { paid: "Paid", retrying: "Retrying", failed: "Not paid", skipped: "Skipped", reminded: "Reminded", pending: "Due" };

export default function AutopayDetail() {
  const router = useRouter();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const { toast } = useToast();
  const { id } = useLocalSearchParams<{ id: string }>();
  const { data: a, isLoading, refetch } = useQuery({ queryKey: ["autopay", id], queryFn: () => fetchAutopay(String(id)), enabled: !!id });
  const [newAmount, setNewAmount] = useState("");
  const [pinOpen, setPinOpen] = useState(false);
  const after = () => { refetch(); qc.invalidateQueries({ queryKey: ["autopays"] }); };
  const act = async (action: "pause" | "resume" | "skip" | "cancel", ok: string) => {
    try { await autopayAction(String(id), action); after(); toast({ title: ok }); }
    catch (e: any) { toast({ title: "Couldn't do that", description: e.message, variant: "destructive" }); }
  };
  const changeAmount = async (pin?: string) => {
    await editAutopay(String(id), { amount: newAmount, ...(pin ? { pin } : {}) });
    setPinOpen(false); setNewAmount(""); after(); toast({ title: "Amount updated" });
  };

  const sym = a?.currency ? getCurrency(a.currency as any).symbol : "";
  const open = a && (a.status === "active" || a.status === "paused");
  return (
    <View style={[st.container, { backgroundColor: colors.background }]}>
      <View style={[st.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => router.back()} style={st.back} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color="#fff" /></TouchableOpacity>
        <Text style={st.headerTitle}>Autopay</Text>
        <View style={{ width: 40 }} />
      </View>
      {isLoading || !a ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 40 }} /> : (
        <ScrollView contentContainerStyle={st.body}>
          <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <Text style={{ color: colors.textMuted }}>{a.billName}{a.payee.label ? ` · ${a.payee.label}` : ""}</Text>
            <Text style={{ color: colors.text, fontSize: 30, fontWeight: "800" }}>{sym}{Number(a.amount).toFixed(2)} <Text style={{ fontSize: 15, color: colors.textMuted, fontWeight: "600" }}>{a.frequency}</Text></Text>
            <Text style={{ color: AUTOPAY_STATUS[a.status].color, fontWeight: "700" }}>{AUTOPAY_STATUS[a.status].label}{a.pausedReason ? ` — ${a.pausedReason}` : ""}</Text>
            {a.nextDueDate && <Text style={{ color: colors.text, marginTop: 6 }}>Next: {format(new Date(a.nextDueDate), "EEEE d MMMM yyyy")}</Text>}
            <Text style={{ color: colors.textMuted, marginTop: 4 }}>
              {a.payee.type === "reminder" ? "Reminder only — no money moves." : `${a.paymentsMade} paid${a.maxPayments ? ` of ${a.maxPayments}` : ""}${a.endDate ? ` · ends ${format(new Date(a.endDate), "d MMM yyyy")}` : ""}`}
            </Text>
          </View>

          {open && (
            <View style={st.actions}>
              {a.status === "active" ? <Btn icon="pause" label="Pause" onPress={() => act("pause", "Paused")} colors={colors} />
                : <Btn icon="play" label="Resume" onPress={() => act("resume", "Resumed")} colors={colors} />}
              {a.status === "active" && <Btn icon="play-skip-forward" label="Skip next" onPress={() => act("skip", "Next one skipped")} colors={colors} />}
              <Btn icon="close-circle" label="Cancel" danger colors={colors} onPress={() => Alert.alert("Cancel this autopay?", "No more payments will be made.", [
                { text: "Keep it", style: "cancel" }, { text: "Cancel autopay", style: "destructive", onPress: () => act("cancel", "Autopay cancelled") }])} />
            </View>
          )}
          {open && (
            <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>Change the amount</Text>
              <TextInput value={newAmount} onChangeText={setNewAmount} keyboardType="decimal-pad" placeholder={Number(a.amount).toFixed(2)} placeholderTextColor={colors.textMuted}
                style={[st.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="New amount" />
              <TouchableOpacity style={[st.primary, !(Number(newAmount) > 0) && { opacity: 0.5 }]} disabled={!(Number(newAmount) > 0)}
                onPress={() => (a.payee.type === "reminder" ? changeAmount().catch((e) => toast({ title: e.message, variant: "destructive" })) : setPinOpen(true))}>
                <Text style={st.primaryText}>Update{a.payee.type !== "reminder" ? " with PIN" : ""}</Text>
              </TouchableOpacity>
            </View>
          )}

          <Text style={[st.section, { color: colors.text }]}>History</Text>
          {!a.runs?.length && <Text style={{ color: colors.textMuted }}>Nothing yet.</Text>}
          {a.runs?.map((r) => (
            <View key={r.dueDate} style={[st.card, st.row, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <View style={{ flex: 1 }}>
                <Text style={{ color: colors.text, fontWeight: "600" }}>{format(new Date(r.dueDate), "d MMM yyyy")}</Text>
                {r.error && <Text style={{ color: colors.textMuted, fontSize: 12 }}>{r.error}</Text>}
                {r.status === "retrying" && r.nextAttemptAt && <Text style={{ color: "#B45309", fontSize: 12 }}>Trying again {format(new Date(r.nextAttemptAt), "d MMM HH:mm")}</Text>}
              </View>
              <Text style={{ color: colors.text }}>{sym}{Number(r.amount).toFixed(2)}</Text>
              <Text style={{ color: r.status === "paid" ? "#10B981" : r.status === "failed" ? "#DC2626" : colors.textMuted, fontWeight: "700", minWidth: 70, textAlign: "right" }}>{RUN[r.status] ?? r.status}</Text>
            </View>
          ))}
        </ScrollView>
      )}
      <PinPrompt visible={pinOpen} title="Change autopay amount" onCancel={() => setPinOpen(false)} onSubmit={(pin) => changeAmount(pin)} />
    </View>
  );
}

function Btn({ icon, label, onPress, danger, colors }: { icon: keyof typeof Ionicons.glyphMap; label: string; onPress: () => void; danger?: boolean; colors: any }) {
  return (
    <TouchableOpacity onPress={onPress} style={[st.btn, { backgroundColor: colors.card, borderColor: colors.border }]} accessibilityRole="button">
      <Ionicons name={icon} size={20} color={danger ? "#DC2626" : PRIMARY} />
      <Text style={{ color: danger ? "#DC2626" : colors.text, fontWeight: "700", fontSize: 13 }}>{label}</Text>
    </TouchableOpacity>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16, paddingHorizontal: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { color: "#fff", fontSize: 18, fontWeight: "700" },
  body: { padding: 16, gap: 12, paddingBottom: 48 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 8 },
  row: { flexDirection: "row", alignItems: "center", gap: 12 },
  actions: { flexDirection: "row", gap: 10 },
  btn: { flex: 1, borderWidth: 1, borderRadius: 14, paddingVertical: 12, alignItems: "center", gap: 4 },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, fontSize: 15 },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 14, alignItems: "center" },
  primaryText: { color: "#fff", fontSize: 15, fontWeight: "700" },
  section: { fontSize: 16, fontWeight: "700", marginTop: 8 },
});
