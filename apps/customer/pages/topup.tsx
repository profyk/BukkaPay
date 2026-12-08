/**
 * Add money by card (Stitch in South Africa, DPO Pay in Botswana and the rest of Southern Africa; see
 * components/CardTopUp), or through Yellow Card, the local rail in the customer's own country
 * (South Africa: bank / Instant EFT in ZAR; Botswana: bank or mobile money in BWP).
 * Deposits land in the USD (IB) card wallet by default, at the live rate less the
 * conversion fee shown here, or in the local (LB) wallet when the platform keeps
 * deposits local. Withdrawals live on the Transfer tab.
 */
import { useEffect, useState } from "react";
import { ActivityIndicator, Linking, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { API_BASE, SANDBOX } from "../lib/config";
import { getAuthHeader } from "../lib/auth";
import { bankingOptions, cardTopUpOptions, startYcTopUp, ycOptions, ycTopUpStatus, type YcTopUp } from "../lib/money";
import PaynowTopUp from "../components/PaynowTopUp";
import CardTopUp from "../components/CardTopUp";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";

const PRIMARY = "#7C3AED";
const PENDING_KEY = "yc_pending_topup";
// Mock top-ups can be finished by hand locally and in the sandbox (never in production: the API refuses).
const LOCAL_API = SANDBOX || /localhost|127\.0\.0\.1/.test(API_BASE);

export default function TopUp() {
  const router = useRouter();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const { toast } = useToast();
  const params = useLocalSearchParams<{ section?: string; card?: string; sandbox?: string }>();
  const options = useQuery({ queryKey: ["yc-options"], queryFn: ycOptions, staleTime: 60_000 });
  // Cards across Southern Africa: Stitch in South Africa, DPO Pay in Botswana and the region.
  const cardOpts = useQuery({ queryKey: ["card-topup-options"], queryFn: cardTopUpOptions, staleTime: 60_000 });
  // Zimbabwe: Paynow (EcoCash, OneMoney, InnBucks, O'mari, card) when it's live in the customer's country.
  const banking = useQuery({ queryKey: ["banking-options"], queryFn: bankingOptions, staleTime: 60_000 });
  const paynowMethods = (banking.data?.topUp ?? [])
    .filter((x) => x.provider === "paynow" && x.status === "available")
    .map((x) => x.method)
    .filter((m): m is "mobile_money" | "card" => m === "mobile_money" || m === "card");
  const [amount, setAmount] = useState("");
  const [channel, setChannel] = useState<"bank" | "momo">("bank");
  const [momoNumber, setMomoNumber] = useState("");
  const [networkId, setNetworkId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<YcTopUp | null>(null);
  const [status, setStatus] = useState<string | null>(null);

  const o = options.data;
  const ccy = o?.currency ?? "ZAR";
  const sym = getCurrency(ccy as any).symbol;
  const hasMomo = !!o?.channels.some((c) => c.rampType === "deposit" && c.channelType === "momo");
  const momoNetworks = (o?.networks ?? []).filter((n) => n.channelType === "momo");

  // Coming back from the bank's payment page: resume the last top-up.
  useEffect(() => {
    AsyncStorage.getItem(PENDING_KEY).then((raw) => {
      if (raw && (params.section === "pending" || !pending)) setPending(JSON.parse(raw));
    }).catch(() => {});
  }, []);

  const refresh = async (p: YcTopUp | null = pending) => {
    if (!p) return;
    try {
      const s = await ycTopUpStatus(p.reference);
      setStatus(s.status);
      if (s.status === "completed") {
        await AsyncStorage.removeItem(PENDING_KEY);
        qc.invalidateQueries({ queryKey: ["cards"] });
        qc.invalidateQueries({ queryKey: ["transactions"] });
        toast({ title: "Money added", description: `${getCurrency(s.creditCurrency as any).symbol}${s.credited} is in your ${s.creditCurrency} wallet` });
      } else if (s.status === "failed") {
        await AsyncStorage.removeItem(PENDING_KEY);
      }
    } catch (e: any) {
      toast({ title: "Couldn't check the top-up", description: e.message, variant: "destructive" });
    }
  };

  useEffect(() => {
    if (!pending || status === "completed" || status === "failed") return;
    refresh();
    const t = setInterval(() => refresh(), 8000);
    return () => clearInterval(t);
  }, [pending?.reference, status]);

  const start = async () => {
    const n = Number(amount);
    if (!(n >= 10)) { toast({ title: "Minimum top-up", description: `${sym}10.00`, variant: "destructive" }); return; }
    if (channel === "momo" && (!momoNumber || !networkId)) {
      toast({ title: "Mobile money", description: "Enter your number and choose your network", variant: "destructive" });
      return;
    }
    setBusy(true);
    try {
      const t = await startYcTopUp(n.toFixed(2), channel, channel === "momo" ? momoNumber : undefined,
                                   channel === "momo" ? networkId ?? undefined : undefined);
      setPending(t); setStatus("pending");
      await AsyncStorage.setItem(PENDING_KEY, JSON.stringify(t));
      if (t.redirectUrl) Linking.openURL(t.redirectUrl).catch(() => {});
    } catch (e: any) {
      toast({ title: "Couldn't start the top-up", description: e.message, variant: "destructive" });
    } finally {
      setBusy(false);
    }
  };

  const simulate = async (ok: boolean) => {  // local development only (mock Yellow Card)
    if (!pending) return;
    await fetch(`${API_BASE}/api/dev/yellowcard/simulate`, {
      method: "POST", headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
      body: JSON.stringify({ reference: pending.reference, status: ok ? "complete" : "failed" }),
    });
    refresh();
  };

  const header = (
    <View style={st.header}>
      <TouchableOpacity onPress={() => (router.canGoBack() ? router.back() : router.replace("/(tabs)" as any))}
        accessibilityLabel="Back" style={st.back}>
        <Ionicons name="arrow-back" size={24} color={colors.text} />
      </TouchableOpacity>
      <Text style={[st.title, { color: colors.text }]}>Add money</Text>
      <View style={{ width: 40 }} />
    </View>
  );

  const cardBlock = cardOpts.data && (cardOpts.data.available || cardOpts.data.needsKyc) ? (
    <CardTopUp options={cardOpts.data} resumeRef={params.card && params.card !== "error" ? params.card : undefined}
      sandbox={params.sandbox === "1"} />
  ) : null;

  if (options.isLoading) {
    return <View style={[st.container, { backgroundColor: colors.background }]}>{header}<ActivityIndicator color={PRIMARY} /></View>;
  }

  const other = (
    <View style={{ marginTop: 8 }}>
      <Text style={[st.section, { color: colors.textMuted }]}>OTHER WAYS TO GET PAID</Text>
      <Option icon="link" color="#8B5CF6" title="Get paid by link" sub="Anyone pays you by card, bank or wallet"
        onPress={() => router.push("/(screens)/create-payment-link" as any)} colors={colors} />
      <Option icon="qr-code" color="#F59E0B" title="Receive from a BukkaPay user" sub="Share your QR code or @username, free"
        onPress={() => router.push("/(screens)/my-id" as any)} colors={colors} />
      <Option icon="arrow-up-circle" color="#EA580C" title="Withdraw to bank" sub="On the Transfer tab"
        onPress={() => router.push({ pathname: "/(tabs)/transfer", params: { section: "withdraw" } } as any)} colors={colors} />
    </View>
  );

  if (paynowMethods.length) {
    return (
      <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={st.content} keyboardShouldPersistTaps="handled">
        {header}
        {cardBlock}
        <PaynowTopUp methods={paynowMethods} />
        {other}
      </ScrollView>
    );
  }

  if (!o?.available) {
    return (
      <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={st.content}>
        {header}
        {cardBlock}
        <View style={[st.info, { backgroundColor: "#FEF3C7" }]}>
          <Ionicons name="time-outline" size={18} color="#B45309" />
          <Text style={{ color: "#78350F", flex: 1 }}>
            Bank top-ups in your country are switching on soon. Meanwhile, anyone can pay you with a payment link or your BukkaPay QR code.
          </Text>
        </View>
        {other}
      </ScrollView>
    );
  }

  if (pending) {
    const done = status === "completed", failed = status === "failed";
    return (
      <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={st.content}>
        {header}
        <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border, alignItems: "center", gap: 8 }]}>
          <Ionicons name={done ? "checkmark-circle" : failed ? "close-circle" : "time"} size={48}
            color={done ? "#16A34A" : failed ? "#DC2626" : PRIMARY} />
          <Text style={{ color: colors.text, fontSize: 18, fontWeight: "700" }}>
            {done ? "Money added" : failed ? "Top-up didn't go through" : "Waiting for your payment"}
          </Text>
          <Text style={{ color: colors.textMuted, textAlign: "center" }}>
            {getCurrency(pending.currency as any).symbol}{pending.amount} · ref {pending.reference}
          </Text>
          {!done && !failed && pending.redirectUrl && (
            <TouchableOpacity style={st.primary} onPress={() => Linking.openURL(pending.redirectUrl!)}>
              <Text style={st.primaryText}>Open bank payment (Instant EFT)</Text>
            </TouchableOpacity>
          )}
          {!done && !failed && pending.bankInfo && !pending.redirectUrl && (
            <View style={{ alignSelf: "stretch", gap: 4, marginTop: 4 }}>
              {Object.entries(pending.bankInfo).map(([k, v]) => (
                <Text key={k} style={{ color: colors.text }}><Text style={{ color: colors.textMuted }}>{k}: </Text>{String(v)}</Text>
              ))}
            </View>
          )}
          {!done && !failed && (
            <TouchableOpacity onPress={() => refresh()} style={[st.secondary, { borderColor: colors.border }]}>
              <Text style={{ color: colors.text, fontWeight: "600" }}>I've paid: check now</Text>
            </TouchableOpacity>
          )}
          {LOCAL_API && !done && !failed && (
            <View style={{ flexDirection: "row", gap: 8 }}>
              <TouchableOpacity onPress={() => simulate(true)} style={[st.secondary, { borderColor: colors.border }]}>
                <Text style={{ color: colors.text }}>Simulate paid</Text></TouchableOpacity>
              <TouchableOpacity onPress={() => simulate(false)} style={[st.secondary, { borderColor: colors.border }]}>
                <Text style={{ color: colors.text }}>Simulate failed</Text></TouchableOpacity>
            </View>
          )}
          {(done || failed) && (
            <TouchableOpacity style={st.primary} onPress={async () => { await AsyncStorage.removeItem(PENDING_KEY); setPending(null); setStatus(null); setAmount(""); }}>
              <Text style={st.primaryText}>{failed ? "Try again" : "Add more"}</Text>
            </TouchableOpacity>
          )}
        </View>
      </ScrollView>
    );
  }

  return (
    <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={st.content} keyboardShouldPersistTaps="handled">
      {header}
      {cardBlock}
      {cardBlock && <Text style={[st.section, { color: colors.textMuted, marginTop: 16 }]}>OR BY BANK / MOBILE MONEY</Text>}
      <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.textMuted, fontSize: 13 }}>Amount ({ccy})</Text>
        <TextInput value={amount} onChangeText={(t) => setAmount(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad"
          placeholder="0.00" placeholderTextColor={colors.textMuted} accessibilityLabel="Top-up amount"
          style={[st.input, { color: colors.text, borderColor: colors.border, fontSize: 22, fontWeight: "700" }]} />
        {hasMomo && (
          <View style={st.chips}>
            {(["bank", "momo"] as const).map((c) => (
              <TouchableOpacity key={c} onPress={() => setChannel(c)}
                style={[st.chip, { borderColor: channel === c ? PRIMARY : colors.border, backgroundColor: channel === c ? PRIMARY : "transparent" }]}>
                <Text style={{ color: channel === c ? "#fff" : colors.text, fontWeight: "600" }}>{c === "bank" ? "Bank transfer" : "Mobile money"}</Text>
              </TouchableOpacity>
            ))}
          </View>
        )}
        {channel === "momo" && (
          <>
            <TextInput value={momoNumber} onChangeText={setMomoNumber} keyboardType="phone-pad" placeholder="Mobile money number"
              placeholderTextColor={colors.textMuted} style={[st.input, { color: colors.text, borderColor: colors.border }]} />
            <View style={st.chips}>
              {momoNetworks.map((n) => (
                <TouchableOpacity key={n.id} onPress={() => setNetworkId(n.id)}
                  style={[st.chip, { borderColor: networkId === n.id ? PRIMARY : colors.border, backgroundColor: networkId === n.id ? PRIMARY : "transparent" }]}>
                  <Text style={{ color: networkId === n.id ? "#fff" : colors.text }}>{n.name}</Text>
                </TouchableOpacity>
              ))}
            </View>
          </>
        )}
        <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 10 }}>
          Lands in your USD card wallet (IB) at the live rate, less a 2% conversion fee. No deposit fee.
        </Text>
      </View>
      <TouchableOpacity disabled={busy} onPress={start} style={[st.primary, { marginHorizontal: 16, opacity: busy ? 0.6 : 1 }]}>
        {busy ? <ActivityIndicator color="#fff" /> : <Text style={st.primaryText}>{channel === "bank" ? "Pay with my bank" : "Pay with mobile money"}</Text>}
      </TouchableOpacity>
      <Text style={{ color: colors.textMuted, textAlign: "center", fontSize: 12, marginTop: 8 }}>Secured by Yellow Card</Text>
      {other}
    </ScrollView>
  );
}

function Option({ icon, color, title, sub, onPress, colors }: any) {
  return (
    <TouchableOpacity onPress={onPress} accessibilityRole="button"
      style={[st.option, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <View style={[st.optionIcon, { backgroundColor: color }]}><Ionicons name={icon} size={20} color="#fff" /></View>
      <View style={{ flex: 1 }}>
        <Text style={{ color: colors.text, fontWeight: "600" }}>{title}</Text>
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>{sub}</Text>
      </View>
      <Ionicons name="chevron-forward" size={18} color={colors.textMuted} />
    </TouchableOpacity>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  content: { paddingBottom: 40 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 16, paddingTop: 48, paddingBottom: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 18, fontWeight: "700" },
  card: { margin: 16, borderWidth: 1, borderRadius: 16, padding: 16 },
  info: { flexDirection: "row", gap: 8, margin: 16, padding: 14, borderRadius: 12, alignItems: "flex-start" },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, marginTop: 8, fontSize: 16 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 10 },
  chip: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8 },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, paddingHorizontal: 20, alignItems: "center", alignSelf: "stretch", marginTop: 8 },
  primaryText: { color: "#fff", fontWeight: "700", fontSize: 15 },
  secondary: { borderWidth: 1, borderRadius: 12, paddingVertical: 10, paddingHorizontal: 14, alignItems: "center", marginTop: 6 },
  section: { fontSize: 12, fontWeight: "700", letterSpacing: 0.6, marginHorizontal: 16, marginTop: 8, marginBottom: 6 },
  option: { flexDirection: "row", alignItems: "center", gap: 12, marginHorizontal: 16, marginBottom: 8, borderWidth: 1, borderRadius: 14, padding: 14 },
  optionIcon: { width: 36, height: 36, borderRadius: 10, alignItems: "center", justifyContent: "center" },
});
