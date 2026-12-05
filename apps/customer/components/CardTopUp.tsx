/**
 * Add money with a debit or credit card: Stitch in South Africa, DPO Pay in Botswana and the rest of
 * Southern Africa. The customer pays on the card company's secure page (3-D Secure); this screen then checks
 * the result every few seconds. Card-funded money can be spent at once but can't be sent out of BukkaPay
 * until the hold ends (shown after the top-up).
 */
import { useEffect, useState } from "react";
import { ActivityIndicator, Linking, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQueryClient } from "@tanstack/react-query";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { cardTopUpStatus, simulateCardTopUp, startCardTopUp, type CardTopUp as Pending, type CardTopUpOptions } from "../lib/money";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";

const PRIMARY = "#7C3AED";
const KEY = "card_pending_topup";

export default function CardTopUp({ options, resumeRef, sandbox }: { options: CardTopUpOptions; resumeRef?: string; sandbox?: boolean }) {
  const { colors } = useTheme();
  const { toast } = useToast();
  const router = useRouter();
  const qc = useQueryClient();
  const ccy = options.currency ?? "USD";
  const sym = getCurrency(ccy as any).symbol;
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);

  // Coming back from the card page (or reopening the app): resume the last card top-up.
  useEffect(() => {
    AsyncStorage.getItem(KEY).then((raw) => {
      const saved: Pending | null = raw ? JSON.parse(raw) : null;
      if (resumeRef && (!saved || saved.reference !== resumeRef)) {
        cardTopUpStatus(resumeRef).then(setPending).catch(() => {});
      } else if (saved) setPending(saved);
    }).catch(() => {});
  }, [resumeRef]);

  useEffect(() => {
    if (!pending || pending.status !== "pending") return;
    const check = async () => {
      try {
        const s = await cardTopUpStatus(pending.reference);
        setPending((p) => ({ ...p!, ...s }));
        if (s.status !== "pending") await AsyncStorage.removeItem(KEY);
        if (s.status === "completed") {
          qc.invalidateQueries({ queryKey: ["cards"] });
          qc.invalidateQueries({ queryKey: ["transactions"] });
          toast({ title: "Money added", description: `${getCurrency(s.currency as any).symbol}${s.credited} is in your wallet` });
        }
      } catch { /* keep checking */ }
    };
    check();
    const t = setInterval(check, 4000);
    return () => clearInterval(t);
  }, [pending?.reference, pending?.status]);

  if (options.needsKyc) {
    return (
      <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Row icon="card" title="Add money by card" sub="Verify your ID first: cards are only accepted from verified accounts." colors={colors} />
        <TouchableOpacity style={st.primary} onPress={() => router.push("/(auth)/kyc-verification" as any)}>
          <Text style={st.primaryText}>Verify my ID</Text>
        </TouchableOpacity>
      </View>
    );
  }

  const start = async () => {
    const n = Number(amount);
    const min = Number(options.minimum ?? "0");
    if (!(n >= min)) { toast({ title: "Minimum card top-up", description: `${sym}${min.toFixed(2)}`, variant: "destructive" }); return; }
    setBusy(true);
    try {
      const t = await startCardTopUp(n.toFixed(2));
      setPending(t);
      await AsyncStorage.setItem(KEY, JSON.stringify(t));
      if (t.redirectUrl && !sandbox && !t.redirectUrl.includes("sandbox=1")) Linking.openURL(t.redirectUrl).catch(() => {});
    } catch (e: any) {
      toast({ title: "Couldn't start the card top-up", description: e.message, variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => { await AsyncStorage.removeItem(KEY); setPending(null); setAmount(""); };

  if (pending) {
    const s = pending.status;
    const done = s === "completed", review = s === "review", bad = ["failed", "refunded", "charged_back"].includes(s);
    const isSandbox = !!pending.redirectUrl?.includes("sandbox=1") || sandbox;
    return (
      <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border, alignItems: "center", gap: 8 }]}>
        <Ionicons name={done ? "checkmark-circle" : bad ? "close-circle" : review ? "shield-checkmark" : "time"} size={48}
          color={done ? "#16A34A" : bad ? "#DC2626" : PRIMARY} />
        <Text style={{ color: colors.text, fontSize: 18, fontWeight: "700", textAlign: "center" }}>
          {done ? "Money added" : bad ? "Card top-up didn't go through" : review ? "We're checking this payment" : "Waiting for your card payment"}
        </Text>
        <Text style={{ color: colors.textMuted, textAlign: "center" }}>
          {getCurrency(pending.currency as any).symbol}{pending.amount}{pending.card ? ` · ${pending.card}` : ""} · ref {pending.reference}
        </Text>
        {done && pending.availableToSendAt && (
          <Text style={{ color: colors.textMuted, textAlign: "center", fontSize: 12 }}>
            Spend it now with your card or at shops. Sending it out of BukkaPay opens {new Date(pending.availableToSendAt).toLocaleString()}.
          </Text>
        )}
        {review && (
          <Text style={{ color: colors.textMuted, textAlign: "center", fontSize: 12 }}>
            For your safety we check some card payments by hand, usually within a working day. If we can't accept it, it goes back to your card.
          </Text>
        )}
        {s === "pending" && pending.redirectUrl && !isSandbox && (
          <TouchableOpacity style={st.primary} onPress={() => Linking.openURL(pending.redirectUrl!)}>
            <Text style={st.primaryText}>Open the card payment page</Text>
          </TouchableOpacity>
        )}
        {s === "pending" && isSandbox && (
          <View style={{ flexDirection: "row", gap: 8 }}>
            <TouchableOpacity onPress={() => simulateCardTopUp(pending.reference, "paid").then(setPending).catch(() => {})}
              style={[st.secondary, { borderColor: colors.border }]}><Text style={{ color: colors.text }}>Simulate paid</Text></TouchableOpacity>
            <TouchableOpacity onPress={() => simulateCardTopUp(pending.reference, "failed").then(setPending).catch(() => {})}
              style={[st.secondary, { borderColor: colors.border }]}><Text style={{ color: colors.text }}>Simulate declined</Text></TouchableOpacity>
          </View>
        )}
        {s !== "pending" && (
          <TouchableOpacity style={st.primary} onPress={reset}>
            <Text style={st.primaryText}>{bad ? "Try again" : "Done"}</Text>
          </TouchableOpacity>
        )}
      </View>
    );
  }

  return (
    <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <Row icon="card" title="Add money by card" sub={`Visa or Mastercard, secured by ${options.provider ?? "your card company"}`} colors={colors} />
      <Text style={{ color: colors.textMuted, fontSize: 13, marginTop: 12 }}>Amount ({ccy})</Text>
      <TextInput value={amount} onChangeText={(t) => setAmount(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad"
        placeholder="0.00" placeholderTextColor={colors.textMuted} accessibilityLabel="Card top-up amount"
        style={[st.input, { color: colors.text, borderColor: colors.border }]} />
      <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 8 }}>
        {Number(options.feePercent ?? "0") > 0 ? `Card fee ${options.feePercent}%. ` : "No card fee. "}
        Minimum {sym}{options.minimum}. Daily card limit about USD {options.dailyLimitUsd}.
        {" "}You can spend it straight away; sending it out of BukkaPay opens after {options.holdHours} hours.
      </Text>
      <TouchableOpacity disabled={busy} onPress={start} style={[st.primary, { opacity: busy ? 0.6 : 1 }]}>
        {busy ? <ActivityIndicator color="#fff" /> : <Text style={st.primaryText}>Pay by card</Text>}
      </TouchableOpacity>
    </View>
  );
}

function Row({ icon, title, sub, colors }: any) {
  return (
    <View style={{ flexDirection: "row", gap: 12, alignItems: "center" }}>
      <View style={st.icon}><Ionicons name={icon} size={20} color="#fff" /></View>
      <View style={{ flex: 1 }}>
        <Text style={{ color: colors.text, fontWeight: "700" }}>{title}</Text>
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>{sub}</Text>
      </View>
    </View>
  );
}

const st = StyleSheet.create({
  card: { margin: 16, marginBottom: 0, borderWidth: 1, borderRadius: 16, padding: 16 },
  icon: { width: 36, height: 36, borderRadius: 10, alignItems: "center", justifyContent: "center", backgroundColor: "#0EA5E9" },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, marginTop: 8, fontSize: 22, fontWeight: "700" },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, paddingHorizontal: 20, alignItems: "center", alignSelf: "stretch", marginTop: 12 },
  primaryText: { color: "#fff", fontWeight: "700", fontSize: 15 },
  secondary: { borderWidth: 1, borderRadius: 12, paddingVertical: 10, paddingHorizontal: 14, alignItems: "center", marginTop: 6 },
});
