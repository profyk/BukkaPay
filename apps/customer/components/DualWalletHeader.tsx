/**
 * IB (USD, international, funds the Visa card) + LB (local ZAR / BWP) at a glance:
 * combined total with a USD / local toggle, the two wallets below, and Move IB ⇄ LB.
 * The total is for display at the live mid rate; moves are always quoted first.
 */
import { useState } from "react";
import { ActivityIndicator, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { API_BASE } from "../lib/config";
import { getAuthHeader } from "../lib/auth";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import FlipCard, { useBalanceReveal } from "./FlipCard";

type Wallet = { id: string; currency: string; balance: string };
export type Portfolio = {
  ib: Wallet | null; lb: Wallet | null; localCurrency: string | null;
  totalUsd: string | null; totalLocal: string | null;
  rate: { from: string; to: string; value: string; source: string } | null;
};

export async function fetchPortfolio(): Promise<Portfolio> {
  const r = await fetch(`${API_BASE}/api/wallets/portfolio`, { headers: await getAuthHeader() });
  if (!r.ok) throw new Error("Couldn't load your wallets");
  return r.json();
}

const NAVY = "#001A72";
const money = (ccy: string, v: string | number | null | undefined) =>
  `${getCurrency(ccy as any).symbol}${Number(v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

export default function DualWalletHeader({ hidden = false }: { hidden?: boolean }) {
  const router = useRouter();
  const { colors } = useTheme();
  const { data: p, isLoading } = useQuery({ queryKey: ["cards", "portfolio"], queryFn: fetchPortfolio, staleTime: 30_000 });
  const [inLocal, setInLocal] = useState(false);
  // Hidden by default like the wallet card: tap the total card to flip to the balances.
  const { revealed, toggle } = useBalanceReveal();

  if (isLoading) return <View style={[st.hero, { justifyContent: "center" }]}><ActivityIndicator color="#fff" /></View>;
  if (!p || !p.ib || !p.lb) return null; // single-wallet customers keep the classic card

  const local = p.lb.currency;
  const totalCcy = inLocal ? local : "USD";
  const total = inLocal ? p.totalLocal : p.totalUsd;
  const mask = (s: string) => (hidden || !revealed ? "••••" : s);

  const front = (
    <View style={[st.hero, st.heroFront]}>
      <Text style={st.heroLabel}>Your BukkaPay wallets</Text>
      <View style={st.tapHint}>
        <Ionicons name="eye-off-outline" size={16} color="rgba(255,255,255,0.8)" />
        <Text style={st.tapHintText}>Tap to see your balances</Text>
      </View>
      <Text style={st.heroRate}>International (USD) · Local ({local})</Text>
    </View>
  );

  const back = (
      <View style={st.hero} accessibilityLabel="Total balance">
        <View style={st.row}>
          <Text style={st.heroLabel}>Total balance</Text>
          <View style={st.toggle} accessibilityRole="tablist">
            {(["USD", local] as const).map((c) => {
              const on = (c === local) === inLocal;
              return (
                <TouchableOpacity key={c} onPress={() => setInLocal(c === local)} accessibilityRole="tab"
                  accessibilityState={{ selected: on }} style={[st.toggleChip, on && st.toggleOn]}>
                  <Text style={{ color: on ? NAVY : "rgba(255,255,255,0.8)", fontWeight: "700", fontSize: 12 }}>{c}</Text>
                </TouchableOpacity>
              );
            })}
          </View>
        </View>
        <Text style={st.heroTotal}>{mask(money(totalCcy, total))}</Text>
        {p.rate && (
          <Text style={st.heroRate}>
            1 USD ≈ {(1 / Number(p.rate.value)).toFixed(2)} {local} · {p.rate.source === "market" ? "live rate" : "our rate"}
          </Text>
        )}
        <Text style={[st.heroRate, { marginTop: 6 }]}>Tap to hide · hides by itself in 20 s</Text>
      </View>
  );

  return (
    <View>
      <FlipCard revealed={revealed && !hidden} onPress={toggle} front={front} back={back} label="Total balance card"
        disabled={hidden} />

      <View style={st.cards}>
        <WalletTile tag="IB" title="International" sub="USD · funds your Visa card" ccy="USD" balance={mask(money("USD", p.ib.balance))}
          icon="globe-outline" colors={colors} />
        <WalletTile tag="LB" title="Local" sub={`${local} · local pay & withdrawals`} ccy={local} balance={mask(money(local, p.lb.balance))}
          icon="home-outline" colors={colors} />
      </View>

      <TouchableOpacity onPress={() => router.push("/(screens)/swap" as any)} accessibilityRole="button"
        style={[st.move, { borderColor: colors.border, backgroundColor: colors.card }]}>
        <Ionicons name="swap-horizontal" size={18} color={colors.primary} />
        <Text style={{ color: colors.primary, fontWeight: "700" }}>Move IB ⇄ LB</Text>
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>live rate, fee shown first</Text>
      </TouchableOpacity>
    </View>
  );
}

function WalletTile({ tag, title, sub, balance, icon, colors }: {
  tag: string; title: string; sub: string; ccy: string; balance: string; icon: any; colors: any;
}) {
  return (
    <View style={[st.tile, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <View style={st.row}>
        <View style={[st.tag, { backgroundColor: tag === "IB" ? "#E0E7FF" : "#DCFCE7" }]}>
          <Text style={{ color: tag === "IB" ? NAVY : "#15803D", fontWeight: "800", fontSize: 11 }}>{tag}</Text>
        </View>
        <Ionicons name={icon} size={16} color={colors.textMuted} />
      </View>
      <Text style={{ color: colors.text, fontWeight: "700", marginTop: 8 }}>{title}</Text>
      <Text style={{ color: colors.text, fontSize: 20, fontWeight: "800", marginTop: 2 }}>{balance}</Text>
      <Text style={{ color: colors.textMuted, fontSize: 11, marginTop: 2 }}>{sub}</Text>
    </View>
  );
}

const st = StyleSheet.create({
  hero: { backgroundColor: NAVY, borderRadius: 20, padding: 18, minHeight: 150 },
  heroFront: { justifyContent: "space-between" },
  tapHint: { flexDirection: "row", alignItems: "center", gap: 8, alignSelf: "flex-start", paddingVertical: 6,
             paddingHorizontal: 12, borderRadius: 999, backgroundColor: "rgba(255,255,255,0.12)", marginVertical: 10 },
  tapHintText: { color: "rgba(255,255,255,0.9)", fontSize: 13, fontWeight: "600" },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  heroLabel: { color: "rgba(255,255,255,0.75)", fontWeight: "600" },
  heroTotal: { color: "#fff", fontSize: 32, fontWeight: "800", marginTop: 8, letterSpacing: -0.5 },
  heroRate: { color: "rgba(255,255,255,0.6)", fontSize: 12, marginTop: 4 },
  toggle: { flexDirection: "row", backgroundColor: "rgba(255,255,255,0.15)", borderRadius: 999, padding: 3 },
  toggleChip: { paddingHorizontal: 12, paddingVertical: 4, borderRadius: 999 },
  toggleOn: { backgroundColor: "#fff" },
  cards: { flexDirection: "row", gap: 10, marginTop: 12 },
  tile: { flex: 1, borderWidth: 1, borderRadius: 16, padding: 14 },
  tag: { borderRadius: 6, paddingHorizontal: 6, paddingVertical: 2 },
  move: { flexDirection: "row", alignItems: "center", gap: 8, marginTop: 10, borderWidth: 1, borderRadius: 14,
          paddingVertical: 12, paddingHorizontal: 14 },
});
