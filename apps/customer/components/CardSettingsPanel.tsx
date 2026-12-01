/**
 * Smart card routing between the LB (local) and IB (USD) wallets:
 *  - Auto-convert: when the paying wallet is short, cover the rest from the other wallet (live rate + spread).
 *  - Priority: "Local first for local swipes" (LB pays ZAR/BWP shops 1:1, no FX fee) or "Always USD first".
 * Changes are confirmed with the PIN by the parent (same flow as the other card controls).
 */
import { StyleSheet, Switch, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import type { CardAuthorization, CardControls } from "../lib/api";
import { getCurrency } from "../lib/currency";

type Props = {
  controls: CardControls; localCurrency: string; colors: any; disabled?: boolean;
  onChange: (changes: Partial<CardControls>) => void;
};

export default function CardSettingsPanel({ controls, localCurrency, colors, disabled, onChange }: Props) {
  const autoFx = controls.autoFx ?? true;
  const priority = controls.priority ?? "local_first";
  const choice = (value: "local_first" | "usd_first", title: string, sub: string) => {
    const on = priority === value;
    return (
      <TouchableOpacity key={value} disabled={disabled || on} onPress={() => onChange({ priority: value })}
        accessibilityRole="radio" accessibilityState={{ selected: on }}
        style={[st.choice, { borderColor: on ? colors.primary : colors.border, backgroundColor: on ? colors.primaryLight : "transparent" }]}>
        <Ionicons name={on ? "radio-button-on" : "radio-button-off"} size={18} color={on ? colors.primary : colors.textMuted} />
        <View style={{ flex: 1 }}>
          <Text style={{ color: colors.text, fontWeight: "600" }}>{title}</Text>
          <Text style={{ color: colors.textMuted, fontSize: 12 }}>{sub}</Text>
        </View>
      </TouchableOpacity>
    );
  };
  return (
    <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <Text style={[st.title, { color: colors.text }]}>Which wallet pays</Text>
      <View style={st.row}>
        <View style={{ flex: 1 }}>
          <Text style={{ color: colors.text, fontWeight: "600" }}>Auto-convert when a wallet is low</Text>
          <Text style={{ color: colors.textMuted, fontSize: 12 }}>
            {autoFx
              ? `If USD is short, the rest comes from your ${localCurrency} wallet (and the other way round) at our live rate.`
              : "Off: a payment is declined if the paying wallet doesn't have enough."}
          </Text>
        </View>
        <Switch value={autoFx} disabled={disabled} onValueChange={(v) => onChange({ autoFx: v })}
          trackColor={{ true: colors.primary }} accessibilityLabel={`Auto-convert ${autoFx ? "on" : "off"}`} />
      </View>
      <Text style={[st.sub, { color: colors.textMuted }]}>SPENDING PRIORITY</Text>
      {choice("local_first", "Local first for local swipes", `${localCurrency} shops are paid from your LB wallet 1:1, no FX fee. Everything else from USD.`)}
      {choice("usd_first", "Always USD first", "Every payment is paid from your IB (USD) wallet first.")}
    </View>
  );
}

/** "Paid R250.00 • Funded via Local Balance (LB)" / "Funded via IB ($15.00) + Auto-FX from LB (R95.20)". */
export function fundingText(a: CardAuthorization): string | null {
  const legs = a.funding?.legs;
  if (!legs || legs.length === 0) return null;
  const money = (c: string, v: string) => `${getCurrency(c as any).symbol}${Number(v).toFixed(2)}`;
  if (legs.length === 1) {
    const l = legs[0];
    return l.wallet === "LB" ? "Funded via Local Balance (LB)" : `Funded via International Balance (IB)`;
  }
  return "Funded via " + legs.map((l, i) => `${i > 0 ? "Auto-FX from " : ""}${l.wallet} (${money(l.currency, l.amount)})`).join(" + ");
}

const st = StyleSheet.create({
  panel: { borderWidth: 1, borderRadius: 16, padding: 16, marginTop: 16, gap: 10 },
  title: { fontSize: 16, fontWeight: "700" },
  row: { flexDirection: "row", alignItems: "center", gap: 12 },
  sub: { fontSize: 11, fontWeight: "700", letterSpacing: 0.6, marginTop: 4 },
  choice: { flexDirection: "row", alignItems: "center", gap: 10, borderWidth: 1, borderRadius: 12, padding: 12 },
});
