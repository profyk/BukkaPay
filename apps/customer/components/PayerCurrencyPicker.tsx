/**
 * Who pays this link, and where you get paid.
 * - "Who's paying?": the payer's country sets the link currency (UK -> £, USA -> $, euro countries -> €).
 * - "Get paid in": your USD wallet (IB) or your local wallet (LB). BukkaPay converts at the live rate;
 *   the estimate below shows what lands after the conversion and link fees.
 */
import { useEffect, useMemo, useState } from "react";
import { FlatList, Modal, Pressable, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { API_BASE } from "../lib/config";
import { getAuthHeader } from "../lib/auth";
import { COUNTRIES, type Country } from "../lib/countries";

export type LinkFxQuote = {
  payerCurrency: string; receiveCurrency: string; amount: string; rate: string;
  conversionFee: string; linkFee: string; estimatedReceive: string; cardCheckout: boolean;
};

const SYM: Record<string, string> = { USD: "$", GBP: "£", EUR: "€", ZAR: "R", BWP: "P", NGN: "₦", KES: "KSh ", GHS: "GH₵" };
export const symbolOf = (ccy?: string | null) => (ccy ? SYM[ccy] ?? `${ccy} ` : "");

export async function fetchLinkFxQuote(payerCountry: string, receiveIn: "usd" | "local", amount: string): Promise<LinkFxQuote> {
  const res = await fetch(`${API_BASE}/api/payment-links/fx-quote`, {
    method: "POST", headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
    body: JSON.stringify({ payerCountry, receiveIn, amount }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "No rate right now");
  return data;
}

type Props = {
  colors: any; primary: string; payer: Country; onPayer: (c: Country) => void;
  receiveIn: "usd" | "local"; onReceiveIn: (v: "usd" | "local") => void; localCurrency: string | null;
  amount: string; onQuote?: (q: LinkFxQuote | null) => void;
};

export default function PayerCurrencyPicker({ colors, primary, payer, onPayer, receiveIn, onReceiveIn, localCurrency, amount, onQuote }: Props) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [quote, setQuote] = useState<LinkFxQuote | null>(null);
  const [error, setError] = useState<string | null>(null);
  const list = useMemo(() => {
    const q = search.trim().toLowerCase();
    const all = [...COUNTRIES].sort((a, b) => a.name.localeCompare(b.name));
    return q ? all.filter((c) => c.name.toLowerCase().includes(q) || c.code.toLowerCase() === q) : all;
  }, [search]);

  useEffect(() => {
    setError(null);
    const n = Number(amount);
    if (!(n > 0)) { setQuote(null); onQuote?.(null); return; }
    const t = setTimeout(() => {
      fetchLinkFxQuote(payer.code, receiveIn, n.toFixed(2))
        .then((q) => { setQuote(q); onQuote?.(q); })
        .catch((e) => { setQuote(null); onQuote?.(null); setError(e.message); });
    }, 350);
    return () => clearTimeout(t);
  }, [payer.code, receiveIn, amount]);

  const payCcy = quote?.payerCurrency ?? payer.currency;
  const recv = quote?.receiveCurrency ?? (receiveIn === "usd" || !localCurrency ? "USD" : localCurrency);

  return (
    <View style={{ paddingHorizontal: 20, gap: 10 }}>
      <TouchableOpacity accessibilityRole="button" accessibilityLabel="Who's paying" onPress={() => setOpen(true)}
        style={[st.row, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ fontSize: 22 }}>{payer.flag}</Text>
        <View style={{ flex: 1 }}>
          <Text style={{ color: colors.textMuted, fontSize: 12 }}>Who's paying?</Text>
          <Text style={{ color: colors.text, fontWeight: "700" }}>Someone in {payer.name} · pays in {payCcy}</Text>
        </View>
        <Ionicons name="chevron-down" size={18} color={colors.textMuted} />
      </TouchableOpacity>

      <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
        <Text style={{ color: colors.textMuted, fontSize: 13 }}>Get paid in</Text>
        {([["usd", "USD · IB"], ...(localCurrency ? [["local", `${localCurrency} · LB`]] : [])] as ["usd" | "local", string][]).map(([v, l]) => (
          <TouchableOpacity key={v} onPress={() => onReceiveIn(v)} accessibilityRole="radio" accessibilityState={{ selected: receiveIn === v }}
            style={[st.chip, { borderColor: receiveIn === v ? primary : colors.border, backgroundColor: receiveIn === v ? primary : "transparent" }]}>
            <Text style={{ color: receiveIn === v ? "#fff" : colors.text, fontWeight: "700", fontSize: 13 }}>{l}</Text>
          </TouchableOpacity>
        ))}
      </View>

      {quote && payCcy !== recv && (
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>
          They pay {symbolOf(payCcy)}{Number(quote.amount).toFixed(2)}. You get ≈ {symbolOf(recv)}{Number(quote.estimatedReceive).toFixed(2)} in your {recv} wallet
          (rate 1 {payCcy} = {Number(quote.rate).toFixed(4)} {recv}, conversion {symbolOf(recv)}{quote.conversionFee}{Number(quote.linkFee) ? `, link fee ${symbolOf(recv)}${quote.linkFee}` : ""}). Final amount uses the rate when they pay.
        </Text>
      )}
      {quote && payCcy === recv && Number(quote.linkFee) > 0 && (
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>You get {symbolOf(recv)}{Number(quote.estimatedReceive).toFixed(2)} after the {symbolOf(recv)}{quote.linkFee} link fee.</Text>
      )}
      {quote && !quote.cardCheckout && !["ZAR", "BWP", "USD"].includes(payCcy) && (
        <Text style={{ color: "#B45309", fontSize: 12 }}>
          Card payments for payers abroad are switching on soon. Until then, {payer.name} payers can't pay this link in {payCcy}.
        </Text>
      )}
      {error && <Text style={{ color: "#DC2626", fontSize: 12 }}>{error}</Text>}

      <Modal visible={open} animationType="slide" onRequestClose={() => setOpen(false)}>
        <View style={[st.sheet, { backgroundColor: colors.background }]}>
          <View style={st.sheetHeader}>
            <Text style={{ color: colors.text, fontSize: 18, fontWeight: "700" }}>Where is the payer?</Text>
            <Pressable onPress={() => setOpen(false)} accessibilityLabel="Close"><Ionicons name="close" size={24} color={colors.text} /></Pressable>
          </View>
          <TextInput value={search} onChangeText={setSearch} placeholder="Search country" placeholderTextColor={colors.textMuted}
            style={[st.search, { color: colors.text, borderColor: colors.border }]} />
          <FlatList data={list} keyExtractor={(c) => c.code} keyboardShouldPersistTaps="handled"
            renderItem={({ item }) => (
              <TouchableOpacity onPress={() => { onPayer(item); setOpen(false); setSearch(""); }}
                style={[st.item, { borderColor: colors.border }]}>
                <Text style={{ fontSize: 22 }}>{item.flag}</Text>
                <Text style={{ color: colors.text, flex: 1 }}>{item.name}</Text>
                <Text style={{ color: colors.textMuted }}>{item.currency}</Text>
              </TouchableOpacity>
            )} />
        </View>
      </Modal>
    </View>
  );
}

const st = StyleSheet.create({
  row: { flexDirection: "row", alignItems: "center", gap: 12, borderWidth: 1, borderRadius: 14, padding: 12 },
  chip: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6 },
  sheet: { flex: 1, paddingTop: 48, paddingHorizontal: 16 },
  sheetHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginBottom: 12 },
  search: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 10, marginBottom: 8 },
  item: { flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 12, borderBottomWidth: StyleSheet.hairlineWidth },
});
