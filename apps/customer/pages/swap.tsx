/**
 * Move money between your own wallets: LB (local: ZAR / BWP) ⇄ IB (USD, funds your Visa card).
 * Live market rate, the fee shown on top (never hidden in the rate), PIN to confirm.
 * Replaces the old multi-currency "Swap".
 */
import { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchCards } from "../lib/api";
import { moveCurrency, moveQuote, type MoveQuote } from "../lib/money";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import PinPrompt from "../components/PinPrompt";

const PRIMARY = "#7C3AED";

export default function MoveMoney() {
  const router = useRouter();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const { toast } = useToast();
  const { data: wallets = [], isLoading } = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const lb = useMemo(() => (wallets as any[]).find((w) => w.walletType === "local_sub"), [wallets]);
  const ib = useMemo(() => (wallets as any[]).find((w) => w.walletType === "core_usd"), [wallets]);
  const [toIb, setToIb] = useState(true);
  const [amount, setAmount] = useState("");
  const [quote, setQuote] = useState<MoveQuote | null>(null);
  const [quoting, setQuoting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pinOpen, setPinOpen] = useState(false);

  const from = toIb ? lb : ib;
  const to = toIb ? ib : lb;
  const sym = (c?: string) => (c ? getCurrency(c as any).symbol : "");

  useEffect(() => {
    setQuote(null); setError(null);
    const n = Number(amount);
    if (!from || !to || !amount || !(n > 0)) return;
    const t = setTimeout(async () => {
      setQuoting(true);
      try { setQuote(await moveQuote(from.currency, to.currency, n.toFixed(2))); }
      catch (e: any) { setError(e.message || "No rate right now"); }
      finally { setQuoting(false); }
    }, 400);
    return () => clearTimeout(t);
  }, [amount, toIb, from?.currency, to?.currency]);

  const confirm = async (pin: string) => {
    if (!quote || !from || !to) return;
    const res = await moveCurrency(from.currency, to.currency, quote.amount, quote.receive, pin);
    setPinOpen(false);
    qc.invalidateQueries({ queryKey: ["cards"] });
    qc.invalidateQueries({ queryKey: ["transactions"] });
    toast({ title: "Money moved", description: `${sym(res.fromCurrency)}${res.total} → ${sym(res.toCurrency)}${res.receive}` });
    setAmount("");
    if (router.canGoBack()) router.back(); else router.replace("/(tabs)/wallet" as any);
  };

  const header = (
    <View style={st.header}>
      <TouchableOpacity onPress={() => (router.canGoBack() ? router.back() : router.replace("/(tabs)" as any))}
        accessibilityLabel="Back" style={st.back}>
        <Ionicons name="arrow-back" size={24} color={colors.text} />
      </TouchableOpacity>
      <Text style={[st.title, { color: colors.text }]}>Move money</Text>
      <View style={{ width: 40 }} />
    </View>
  );

  if (isLoading) return <View style={[st.container, { backgroundColor: colors.background }]}>{header}<ActivityIndicator color={PRIMARY} /></View>;
  if (!lb || !ib) {
    return (
      <View style={[st.container, { backgroundColor: colors.background }]}>
        {header}
        <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={{ color: colors.text, fontWeight: "700", fontSize: 16 }}>Your USD wallet is your main wallet</Text>
          <Text style={{ color: colors.textMuted, marginTop: 6 }}>
            Moving money applies where you also have a local wallet (South Africa: ZAR, Botswana: BWP).
          </Text>
        </View>
      </View>
    );
  }

  const walletBox = (label: string, w: any, tag: string) => (
    <View style={[st.wallet, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <Text style={[st.tag, { color: PRIMARY }]}>{tag}</Text>
      <Text style={{ color: colors.textMuted, fontSize: 12 }}>{label}</Text>
      <Text style={{ color: colors.text, fontSize: 18, fontWeight: "700" }}>{sym(w.currency)}{Number(w.balance).toFixed(2)}</Text>
      <Text style={{ color: colors.textMuted, fontSize: 12 }}>{w.currency} wallet</Text>
    </View>
  );

  return (
    <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={{ paddingBottom: 40 }}>
      {header}
      <View style={st.row}>
        {walletBox("From", from, from === lb ? "LB · Local" : "IB · International")}
        <TouchableOpacity onPress={() => setToIb(!toIb)} accessibilityRole="button" accessibilityLabel="Switch direction"
          style={[st.flip, { backgroundColor: PRIMARY }]}>
          <Ionicons name="swap-horizontal" size={20} color="#fff" />
        </TouchableOpacity>
        {walletBox("To", to, to === lb ? "LB · Local" : "IB · International")}
      </View>

      <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.textMuted, fontSize: 13 }}>Amount to move ({from.currency})</Text>
        <TextInput value={amount} onChangeText={(t) => setAmount(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad"
          placeholder="0.00" placeholderTextColor={colors.textMuted} accessibilityLabel="Amount to move"
          style={[st.amount, { color: colors.text, borderColor: colors.border }]} />
        {quoting && <ActivityIndicator color={PRIMARY} style={{ marginTop: 8 }} />}
        {!quoting && error && <Text accessibilityRole="alert" style={{ color: "#DC2626", marginTop: 8 }}>{error}</Text>}
        {quote && (
          <View style={{ marginTop: 12, gap: 6 }}>
            <Line label="Rate" value={`1 ${quote.fromCurrency} = ${Number(quote.rate).toFixed(quote.toCurrency === "USD" ? 5 : 3)} ${quote.toCurrency}`} colors={colors} />
            <Line label="Fee (on top)" value={`${sym(quote.fromCurrency)}${quote.fee}`} colors={colors} />
            <Line label="Taken from your wallet" value={`${sym(quote.fromCurrency)}${quote.total}`} colors={colors} bold />
            <Line label="You receive" value={`${sym(quote.toCurrency)}${quote.receive}`} colors={colors} bold accent />
          </View>
        )}
      </View>

      <TouchableOpacity disabled={!quote} onPress={() => setPinOpen(true)} accessibilityRole="button"
        style={[st.primary, { opacity: quote ? 1 : 0.5 }]}>
        <Text style={st.primaryText}>{quote ? `Move ${sym(quote.fromCurrency)}${quote.amount}` : "Move money"}</Text>
      </TouchableOpacity>
      <Text style={{ color: colors.textMuted, textAlign: "center", marginTop: 10, paddingHorizontal: 24, fontSize: 12 }}>
        Live market rate. The fee is shown before you confirm and goes on top of the amount you move.
      </Text>

      <PinPrompt visible={pinOpen} title="Confirm move" subtitle={quote ? `${sym(quote.fromCurrency)}${quote.total} → ${sym(quote.toCurrency)}${quote.receive}` : undefined}
        onCancel={() => setPinOpen(false)} onSubmit={confirm} />
    </ScrollView>
  );
}

function Line({ label, value, colors, bold, accent }: { label: string; value: string; colors: any; bold?: boolean; accent?: boolean }) {
  return (
    <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
      <Text style={{ color: colors.textMuted }}>{label}</Text>
      <Text style={{ color: accent ? "#16A34A" : colors.text, fontWeight: bold ? "700" : "500" }}>{value}</Text>
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 16, paddingTop: 48, paddingBottom: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 18, fontWeight: "700" },
  row: { flexDirection: "row", alignItems: "center", gap: 8, paddingHorizontal: 16 },
  wallet: { flex: 1, borderWidth: 1, borderRadius: 16, padding: 14, gap: 2 },
  tag: { fontSize: 11, fontWeight: "700", letterSpacing: 0.5, marginBottom: 4 },
  flip: { width: 40, height: 40, borderRadius: 20, alignItems: "center", justifyContent: "center" },
  card: { margin: 16, borderWidth: 1, borderRadius: 16, padding: 16 },
  amount: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, fontSize: 22, fontWeight: "700", marginTop: 8 },
  primary: { marginHorizontal: 16, backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 16, alignItems: "center" },
  primaryText: { color: "#fff", fontSize: 16, fontWeight: "700" },
});
