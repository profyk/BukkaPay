/** Autopays: set up a payment once (PIN), BukkaPay pays it on every due date. Or a reminder for bills paid elsewhere. */
import { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, RefreshControl, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { createAutopay, fetchAutopays, type Autopay, type NewAutopay } from "../lib/autopays";
import { fetchCards } from "../lib/api";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import PinPrompt from "../components/PinPrompt";

const PRIMARY = "#7C3AED";
export const AUTOPAY_STATUS: Record<Autopay["status"], { label: string; color: string }> = {
  active: { label: "Active", color: "#10B981" }, paused: { label: "Paused", color: "#F59E0B" },
  cancelled: { label: "Cancelled", color: "#6B7280" }, ended: { label: "Finished", color: "#6B7280" },
};
const FREQ: Autopay["frequency"][] = ["weekly", "monthly", "yearly"];
const tomorrow = () => { const d = new Date(); d.setDate(d.getDate() + 1); return d.toISOString().slice(0, 10); };

export default function Autopays() {
  const router = useRouter();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const { toast } = useToast();
  const { data = [], isLoading, refetch, isRefetching } = useQuery({ queryKey: ["autopays"], queryFn: fetchAutopays });
  const { data: cards = [] } = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const wallets = cards as any[];
  const [adding, setAdding] = useState(false);
  const [kind, setKind] = useState<"wallet" | "reminder">("wallet");
  const [name, setName] = useState("");
  const [to, setTo] = useState("");
  const [amount, setAmount] = useState("");
  const [frequency, setFrequency] = useState<Autopay["frequency"]>("monthly");
  const [start, setStart] = useState(tomorrow());
  const [count, setCount] = useState("");
  const [cardId, setCardId] = useState("");
  const [pinOpen, setPinOpen] = useState(false);
  useEffect(() => { if (!cardId && wallets.length) setCardId((wallets.find((c) => c.isDefault) ?? wallets[0]).id); }, [cards]);
  const card = useMemo(() => wallets.find((c) => c.id === cardId), [cardId, cards]);

  const valid = name.trim() && Number(amount) > 0 && /^\d{4}-\d{2}-\d{2}$/.test(start) && (kind === "reminder" || to.trim());
  const body = (): NewAutopay => ({
    billName: name.trim(), amount, frequency, startDate: start, maxPayments: count ? Number(count) : undefined, remindDaysBefore: 1,
    ...(kind === "wallet" ? { payee: { type: "wallet", to: to.trim() }, fromCardId: cardId } : { currency: card?.currency, payeeLabel: to.trim() || undefined }),
  });
  const reset = () => { setAdding(false); setName(""); setTo(""); setAmount(""); setCount(""); setStart(tomorrow()); };
  const done = async (a: Autopay) => {
    reset(); qc.invalidateQueries({ queryKey: ["autopays"] });
    toast({ title: a.payee.type === "reminder" ? "Reminder set" : "Autopay set up", description: a.nextDueDate ? `First on ${format(new Date(a.nextDueDate), "d MMM yyyy")}` : undefined });
  };
  const save = async () => {
    if (kind === "wallet") { setPinOpen(true); return; }
    try { await done(await createAutopay(body())); } catch (e: any) { toast({ title: "Couldn't save", description: e.message, variant: "destructive" }); }
  };
  const confirm = async (pin: string) => { const a = await createAutopay({ ...body(), pin }); setPinOpen(false); await done(a); };

  const input = [st.input, { color: colors.text, borderColor: colors.border }];
  return (
    <View style={[st.container, { backgroundColor: colors.background }]}>
      <View style={[st.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => router.back()} style={st.back} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color="#fff" /></TouchableOpacity>
        <Text style={st.headerTitle}>Autopays</Text>
        <TouchableOpacity onPress={() => setAdding((v) => !v)} style={st.back} accessibilityLabel="New autopay"><Ionicons name={adding ? "close" : "add"} size={26} color="#fff" /></TouchableOpacity>
      </View>
      <ScrollView contentContainerStyle={st.body} keyboardShouldPersistTaps="handled" refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={PRIMARY} />}>
        {adding && (
          <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <Text style={[st.title, { color: colors.text }]}>New autopay</Text>
            <View style={st.seg}>
              {(["wallet", "reminder"] as const).map((k) => (
                <TouchableOpacity key={k} onPress={() => setKind(k)} style={[st.segBtn, { borderColor: colors.border }, kind === k && { backgroundColor: PRIMARY, borderColor: PRIMARY }]}>
                  <Text style={{ color: kind === k ? "#fff" : colors.text, fontWeight: "700" }}>{k === "wallet" ? "Pay someone on BukkaPay" : "Just remind me"}</Text>
                </TouchableOpacity>
              ))}
            </View>
            <TextInput value={name} onChangeText={setName} placeholder="Name, e.g. Rent or School fees" placeholderTextColor={colors.textMuted} style={input} accessibilityLabel="Autopay name" />
            <TextInput value={to} onChangeText={setTo} autoCapitalize="none" placeholderTextColor={colors.textMuted} style={input}
              placeholder={kind === "wallet" ? "@username, phone or wallet ID" : "Who it's for (optional), e.g. City Power"} accessibilityLabel="Payee" />
            <TextInput value={amount} onChangeText={setAmount} keyboardType="decimal-pad" placeholder={`Amount${card ? ` (${card.currency})` : ""}`} placeholderTextColor={colors.textMuted} style={input} accessibilityLabel="Amount" />
            <View style={st.seg}>
              {FREQ.map((f) => (
                <TouchableOpacity key={f} onPress={() => setFrequency(f)} style={[st.segBtn, { borderColor: colors.border }, frequency === f && { backgroundColor: PRIMARY, borderColor: PRIMARY }]}>
                  <Text style={{ color: frequency === f ? "#fff" : colors.text, fontWeight: "700", textTransform: "capitalize" }}>{f}</Text>
                </TouchableOpacity>
              ))}
            </View>
            <TextInput value={start} onChangeText={setStart} placeholder="First date (YYYY-MM-DD)" placeholderTextColor={colors.textMuted} style={input} accessibilityLabel="First payment date" />
            <TextInput value={count} onChangeText={setCount} keyboardType="number-pad" placeholder="How many times? (empty = until I cancel)" placeholderTextColor={colors.textMuted} style={input} accessibilityLabel="Number of payments" />
            {kind === "wallet" && wallets.length > 1 && (
              <View style={st.seg}>
                {wallets.map((c) => (
                  <TouchableOpacity key={c.id} onPress={() => setCardId(c.id)} style={[st.segBtn, { borderColor: colors.border }, cardId === c.id && { backgroundColor: PRIMARY, borderColor: PRIMARY }]}>
                    <Text style={{ color: cardId === c.id ? "#fff" : colors.text, fontWeight: "700" }}>{c.currency} {getCurrency(c.currency).symbol}{Number(c.balance).toFixed(2)}</Text>
                  </TouchableOpacity>
                ))}
              </View>
            )}
            <Text style={{ color: colors.textMuted, fontSize: 12 }}>
              {kind === "wallet"
                ? "We pay it from your wallet on each date and remind you the day before. If there isn't enough money we try again twice, then pause it and let you know. Pause, skip or cancel any time."
                : "We'll remind you the day before and on the day. No money moves."}
            </Text>
            <TouchableOpacity style={[st.primary, !valid && { opacity: 0.5 }]} disabled={!valid} onPress={save}>
              <Text style={st.primaryText}>{kind === "wallet" ? "Confirm with PIN" : "Save reminder"}</Text>
            </TouchableOpacity>
          </View>
        )}

        {isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 40 }} /> : data.length === 0 && !adding ? (
          <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border, alignItems: "center" }]}>
            <Ionicons name="repeat" size={40} color={PRIMARY} />
            <Text style={[st.title, { color: colors.text, marginTop: 8 }]}>Never miss a payment</Text>
            <Text style={{ color: colors.textMuted, textAlign: "center", marginTop: 4 }}>Rent, school fees, a monthly allowance — set it once and BukkaPay pays it on time.</Text>
            <TouchableOpacity style={[st.primary, { alignSelf: "stretch", marginTop: 12 }]} onPress={() => setAdding(true)}><Text style={st.primaryText}>Set up an autopay</Text></TouchableOpacity>
          </View>
        ) : data.map((a) => {
          const s = AUTOPAY_STATUS[a.status];
          const sym = a.currency ? getCurrency(a.currency as any).symbol : "";
          return (
            <TouchableOpacity key={a.id} onPress={() => router.push({ pathname: "/(screens)/autopay-detail", params: { id: a.id } } as any)}
              style={[st.card, st.row, { backgroundColor: colors.card, borderColor: colors.border }]} accessibilityRole="button">
              <Ionicons name={a.payee.type === "reminder" ? "alarm-outline" : "repeat"} size={24} color={PRIMARY} />
              <View style={{ flex: 1 }}>
                <Text style={{ color: colors.text, fontWeight: "700" }}>{a.billName}</Text>
                <Text style={{ color: colors.textMuted, fontSize: 12 }}>
                  {a.payee.label ? `${a.payee.label} · ` : ""}{a.frequency}{a.nextDueDate ? ` · next ${format(new Date(a.nextDueDate), "d MMM")}` : ""}
                </Text>
                {a.status === "paused" && a.pausedReason && <Text style={{ color: "#B45309", fontSize: 12 }}>{a.pausedReason}</Text>}
              </View>
              <View style={{ alignItems: "flex-end" }}>
                <Text style={{ color: colors.text, fontWeight: "700" }}>{sym}{Number(a.amount).toFixed(2)}</Text>
                <Text style={{ color: s.color, fontSize: 12, fontWeight: "700" }}>{s.label}</Text>
              </View>
            </TouchableOpacity>
          );
        })}
      </ScrollView>
      <PinPrompt visible={pinOpen} title="Approve autopay" subtitle={`${name} · ${amount} ${frequency}`} onCancel={() => setPinOpen(false)} onSubmit={confirm} />
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16, paddingHorizontal: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { color: "#fff", fontSize: 18, fontWeight: "700" },
  body: { padding: 16, gap: 12, paddingBottom: 48 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 10 },
  row: { flexDirection: "row", alignItems: "center", gap: 12 },
  title: { fontSize: 17, fontWeight: "800" },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, fontSize: 15 },
  seg: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  segBtn: { borderWidth: 1, borderRadius: 999, paddingVertical: 8, paddingHorizontal: 14 },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#fff", fontSize: 15, fontWeight: "700" },
});
