/**
 * Zimbabwe top-up through Paynow: EcoCash / OneMoney (approve the prompt on your phone), InnBucks (pay with a
 * code in the InnBucks app), O'mari (enter the code you receive), or card / Zimswitch on Paynow's own page.
 * Money lands in the USD wallet once Paynow confirms; this screen checks every few seconds.
 */
import { useEffect, useState } from "react";
import { ActivityIndicator, Linking, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useQueryClient } from "@tanstack/react-query";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { paynowTopUpStatus, sendPaynowOtp, startPaynowTopUp, type PaynowMethod, type PaynowStart } from "../lib/money";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";

const PRIMARY = "#7C3AED";
const KEY = "paynow_pending_topup";
const METHODS: { value: PaynowMethod; label: string; mobile: boolean }[] = [
  { value: "ecocash", label: "EcoCash", mobile: true },
  { value: "onemoney", label: "OneMoney", mobile: true },
  { value: "innbucks", label: "InnBucks", mobile: true },
  { value: "omari", label: "O'mari", mobile: true },
  { value: "web", label: "Card / Zimswitch", mobile: false },
];

export default function PaynowTopUp({ methods }: { methods: ("mobile_money" | "card")[] }) {
  const { colors } = useTheme();
  const { toast } = useToast();
  const qc = useQueryClient();
  const offered = METHODS.filter((m) => (m.mobile ? methods.includes("mobile_money") : methods.includes("card")));
  const [method, setMethod] = useState<PaynowMethod>(offered[0]?.value ?? "ecocash");
  const [amount, setAmount] = useState("");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<PaynowStart | null>(null);
  const [status, setStatus] = useState<string>("pending");
  const [otp, setOtp] = useState("");

  useEffect(() => { AsyncStorage.getItem(KEY).then((v) => v && setPending(JSON.parse(v))); }, []);
  useEffect(() => {
    if (!pending || status !== "pending") return;
    const check = async () => {
      try {
        const s = await paynowTopUpStatus(pending.reference);
        setStatus(s.status);
        if (s.status === "completed") {
          qc.invalidateQueries();
          toast({ title: "Money added", description: `${s.currency} ${s.credited ?? s.amount} is in your wallet.` });
        }
      } catch { /* keep checking */ }
    };
    check();
    const t = setInterval(check, 4000);
    return () => clearInterval(t);
  }, [pending, status]);

  const start = async () => {
    const n = Number(amount);
    if (!(n >= 1)) { toast({ title: "Enter an amount", description: "The minimum is USD 1.00", variant: "destructive" }); return; }
    const m = METHODS.find((x) => x.value === method)!;
    if (m.mobile && phone.replace(/\D/g, "").length < 9) { toast({ title: "Enter your mobile number", variant: "destructive" }); return; }
    setBusy(true);
    try {
      const r = await startPaynowTopUp(n.toFixed(2), method, m.mobile ? phone : undefined);
      await AsyncStorage.setItem(KEY, JSON.stringify(r));
      setStatus("pending");
      setPending(r);
      if (r.redirectUrl) Linking.openURL(r.redirectUrl);
    } catch (e: any) {
      toast({ title: "Couldn't start the top-up", description: e?.message, variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => { await AsyncStorage.removeItem(KEY); setPending(null); setStatus("pending"); setAmount(""); setOtp(""); };

  if (pending) {
    const done = status === "completed", failed = status === "failed", review = status === "review";
    return (
      <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border, alignItems: "center", gap: 10 }]}>
        <Ionicons name={done ? "checkmark-circle" : failed ? "close-circle" : "time"} size={48}
          color={done ? "#16A34A" : failed ? "#DC2626" : PRIMARY} />
        <Text style={{ color: colors.text, fontSize: 18, fontWeight: "700", textAlign: "center" }}>
          {done ? "Money added" : failed ? "Top-up didn't go through" : review ? "We're checking your payment" : "Approve the payment"}
        </Text>
        <Text style={{ color: colors.textMuted }}>{pending.currency} {pending.amount} · ref {pending.reference}</Text>
        {!done && !failed && !review && (pending.innbucks ? (
          <>
            <Text style={{ color: colors.text, textAlign: "center" }}>Pay in the InnBucks app with this code:</Text>
            <Text selectable style={{ fontSize: 28, fontWeight: "800", letterSpacing: 3, color: colors.text }}>{pending.innbucks.code}</Text>
            <TouchableOpacity style={st.primary} onPress={() => Linking.openURL(pending.innbucks!.deepLink)}>
              <Text style={st.primaryText}>Open InnBucks</Text>
            </TouchableOpacity>
          </>
        ) : pending.needsOtp ? (
          <>
            <Text style={{ color: colors.text, textAlign: "center" }}>Enter the code O'mari sent you:</Text>
            <TextInput value={otp} onChangeText={(t) => setOtp(t.replace(/\D/g, ""))} keyboardType="number-pad" maxLength={8}
              style={[st.input, { color: colors.text, borderColor: colors.border, alignSelf: "stretch", textAlign: "center" }]} />
            <TouchableOpacity style={st.primary} disabled={busy || otp.length < 4} onPress={async () => {
              setBusy(true);
              try { await sendPaynowOtp(pending.reference, otp); } catch (e: any) { toast({ title: "Code not accepted", description: e?.message, variant: "destructive" }); }
              finally { setBusy(false); }
            }}>
              <Text style={st.primaryText}>{busy ? "Sending…" : "Approve payment"}</Text>
            </TouchableOpacity>
          </>
        ) : pending.redirectUrl ? (
          <TouchableOpacity style={st.primary} onPress={() => Linking.openURL(pending.redirectUrl!)}>
            <Text style={st.primaryText}>Open Paynow payment page</Text>
          </TouchableOpacity>
        ) : (
          <Text style={{ color: colors.text, textAlign: "center" }}>
            {pending.instructions || "Check your phone and approve the request with your mobile money PIN."}
          </Text>
        ))}
        {review && <Text style={{ color: colors.textMuted, textAlign: "center" }}>Paynow received a payment we need to check. Don't pay again; we'll update you.</Text>}
        {!done && !failed && !review && <ActivityIndicator color={PRIMARY} />}
        {(done || failed || review) && (
          <TouchableOpacity style={st.primary} onPress={reset}><Text style={st.primaryText}>{failed ? "Try again" : "Done"}</Text></TouchableOpacity>
        )}
      </View>
    );
  }

  return (
    <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border, gap: 10 }]}>
      <Text style={{ color: colors.textMuted, fontSize: 13 }}>Amount (USD)</Text>
      <TextInput value={amount} onChangeText={(t) => setAmount(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad" placeholder="0.00"
        placeholderTextColor={colors.textMuted} accessibilityLabel="Top-up amount"
        style={[st.input, { color: colors.text, borderColor: colors.border, fontSize: 22, fontWeight: "700" }]} />
      <Text style={{ color: colors.textMuted, fontSize: 13 }}>Pay with</Text>
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
        {offered.map((m) => (
          <TouchableOpacity key={m.value} onPress={() => setMethod(m.value)}
            style={[st.chip, { borderColor: method === m.value ? PRIMARY : colors.border, backgroundColor: method === m.value ? PRIMARY : "transparent" }]}>
            <Text style={{ color: method === m.value ? "#fff" : colors.text, fontWeight: "600" }}>{m.label}</Text>
          </TouchableOpacity>
        ))}
      </View>
      {METHODS.find((m) => m.value === method)?.mobile && (
        <TextInput value={phone} onChangeText={setPhone} keyboardType="phone-pad" placeholder="Mobile number, e.g. 0771234567"
          placeholderTextColor={colors.textMuted} style={[st.input, { color: colors.text, borderColor: colors.border }]} />
      )}
      <Text style={{ color: colors.textMuted, fontSize: 12 }}>Lands in your USD wallet as soon as Paynow confirms.</Text>
      <TouchableOpacity disabled={busy} onPress={start} style={[st.primary, { opacity: busy ? 0.6 : 1 }]}>
        {busy ? <ActivityIndicator color="#fff" /> : <Text style={st.primaryText}>Add money</Text>}
      </TouchableOpacity>
      <Text style={{ color: colors.textMuted, textAlign: "center", fontSize: 12 }}>Processed by Paynow · BukkaPay never sees your PIN</Text>
    </View>
  );
}

const st = StyleSheet.create({
  card: { marginHorizontal: 16, borderWidth: 1, borderRadius: 16, padding: 16 },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15 },
  chip: { borderWidth: 1, borderRadius: 20, paddingVertical: 7, paddingHorizontal: 14 },
  primary: { backgroundColor: PRIMARY, borderRadius: 12, paddingVertical: 14, paddingHorizontal: 18, alignItems: "center", alignSelf: "stretch" },
  primaryText: { color: "#fff", fontWeight: "700", fontSize: 15 },
});
