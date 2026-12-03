/**
 * Transfer: every way money moves, in one place.
 *  - Send: to a person, abroad, a supplier, by link or QR.
 *  - My wallets: between your own wallets (instant and free), or convert
 *    between currencies (swap) with a live quote.
 *  - Withdraw: to a South African bank account through Stitch.
 * Every action re-checks the balance on the server; an empty wallet gets a
 * "Top up" prompt instead of a failed payment.
 */
import { useEffect, useMemo, useState } from "react";
import { ActivityIndicator, Platform, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchCards } from "../lib/api";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import PinPrompt from "../components/PinPrompt";
import { rememberBank, savedBank, ycOptions, ycWithdraw, ycWithdrawQuote, type YcWithdrawQuote } from "../lib/money";

type Tab = "send" | "wallets" | "withdraw";
type Wallet = { id: string; title: string; currency: string; balance: string | number; isDefault?: boolean; walletType?: string };

const money = (ccy: string, v: string | number) => `${getCurrency(ccy).symbol}${Number(v || 0).toFixed(2)}`;
const cleanAmount = (t: string) => t.replace(/[^0-9.]/g, "").replace(/(\..*)\./g, "$1").replace(/^(\d*\.\d{0,2}).*$/, "$1");

export default function Transfer() {
  const router = useRouter();
  const params = useLocalSearchParams<{ section?: string }>();
  const { colors } = useTheme();
  const [tab, setTab] = useState<Tab>((["send", "wallets", "withdraw"] as Tab[]).includes(params.section as Tab) ? (params.section as Tab) : "send");
  useEffect(() => { if (params.section && ["send", "wallets", "withdraw"].includes(params.section)) setTab(params.section as Tab); }, [params.section]);

  const wallets = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const list: Wallet[] = (wallets.data as Wallet[]) || [];

  return (
    <ScrollView style={[st.container, { backgroundColor: colors.background }]} contentContainerStyle={st.content} keyboardShouldPersistTaps="handled">
      <View style={st.header}>
        <Text style={[st.title, { color: colors.text }]}>Transfer</Text>
        <Text style={[st.subtitle, { color: colors.textSecondary }]}>Send, move between your wallets, or withdraw to your bank</Text>
      </View>

      <View style={[st.segment, { backgroundColor: colors.card, borderColor: colors.border }]} accessibilityRole="tablist">
        {([["send", "Send", "paper-plane-outline"], ["wallets", "My wallets", "swap-horizontal"], ["withdraw", "Withdraw", "business-outline"]] as [Tab, string, any][]).map(([key, label, icon]) => {
          const on = tab === key;
          return (
            <TouchableOpacity key={key} onPress={() => setTab(key)} accessibilityRole="tab" accessibilityState={{ selected: on }}
              style={[st.segBtn, on && { backgroundColor: colors.primary }]}>
              <Ionicons name={icon} size={16} color={on ? "#fff" : colors.textSecondary} />
              <Text style={[st.segText, { color: on ? "#fff" : colors.textSecondary }]}>{label}</Text>
            </TouchableOpacity>
          );
        })}
      </View>

      {wallets.isLoading ? <ActivityIndicator color={colors.primary} style={{ marginTop: 40 }} />
        : tab === "send" ? <SendHub colors={colors} router={router} />
        : tab === "wallets" ? <BetweenWallets wallets={list} colors={colors} router={router} />
        : <Withdraw wallets={list} colors={colors} router={router} />}
    </ScrollView>
  );
}

/* ─── Send ──────────────────────────────────────────────────────────────── */

function SendHub({ colors, router }: { colors: any; router: any }) {
  const rows: [any, string, string, string][] = [
    ["person-outline", "To a BukkaPay user", "Instant and free, by @username, phone or wallet ID", "/(screens)/send-money"],
    ["people-outline", "Beneficiaries", "The people you pay, saved for one-tap sending", "/(screens)/beneficiaries"],
    ["globe-outline", "Send abroad", "To a bank account or mobile wallet in 12 African countries", "/(screens)/send-abroad"],
    ["briefcase-outline", "Pay a supplier", "Trade invoices, with escrow if you want it", "/(screens)/pay-supplier"],
    ["scan-outline", "Scan to pay", "Pay a shop's BukkaPay QR code", "/(tabs)/scan"],
    ["link-outline", "Request with a link", "Anyone can pay you by card, bank or wallet", "/(screens)/create-payment-link"],
    ["add-circle-outline", "Top up", "Add money from your bank", "/(screens)/topup"],
  ];
  return (
    <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border, paddingVertical: 6 }]}>
      {rows.map(([icon, label, hint, href], i) => (
        <TouchableOpacity key={label} onPress={() => router.push(href as any)} accessibilityRole="button"
          style={[st.navRow, i > 0 && { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border }]}>
          <View style={[st.navIcon, { backgroundColor: colors.primaryLight }]}><Ionicons name={icon} size={20} color={colors.primary} /></View>
          <View style={{ flex: 1 }}>
            <Text style={[st.label, { color: colors.text }]}>{label}</Text>
            <Text style={[st.muted, { color: colors.textMuted }]}>{hint}</Text>
          </View>
          <Ionicons name="chevron-forward" size={18} color={colors.textMuted} />
        </TouchableOpacity>
      ))}
    </View>
  );
}

/* ─── Shared bits ───────────────────────────────────────────────────────── */

function WalletPicker({ label, wallets, value, onChange, colors, exclude }: {
  label: string; wallets: Wallet[]; value: string; onChange: (id: string) => void; colors: any; exclude?: string;
}) {
  return (
    <View style={{ gap: 8 }}>
      <Text style={[st.fieldLabel, { color: colors.textMuted }]}>{label}</Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 10 }}>
        {wallets.filter((w) => w.id !== exclude).map((w) => {
          const on = w.id === value;
          return (
            <TouchableOpacity key={w.id} onPress={() => onChange(w.id)} accessibilityRole="radio" accessibilityState={{ selected: on }}
              style={[st.walletChip, { borderColor: on ? colors.primary : colors.border, backgroundColor: on ? colors.primaryLight : colors.card }]}>
              <Text style={[st.chipCcy, { color: on ? colors.primary : colors.textMuted }]}>{w.currency}</Text>
              <Text style={[st.chipTitle, { color: colors.text }]} numberOfLines={1}>{w.title}</Text>
              <Text style={[st.chipBal, { color: Number(w.balance) > 0 ? colors.text : colors.textMuted }]}>{money(w.currency, w.balance)}</Text>
            </TouchableOpacity>
          );
        })}
      </ScrollView>
    </View>
  );
}

function AmountField({ value, onChange, currency, colors, max }: { value: string; onChange: (v: string) => void; currency: string; colors: any; max?: number }) {
  return (
    <View style={{ gap: 8 }}>
      <Text style={[st.fieldLabel, { color: colors.textMuted }]}>Amount</Text>
      <View style={[st.amountBox, { borderColor: colors.border, backgroundColor: colors.inputBg ?? colors.card }]}>
        <Text style={[st.amountSym, { color: colors.textMuted }]}>{getCurrency(currency).symbol}</Text>
        <TextInput value={value} onChangeText={(t) => onChange(cleanAmount(t))} keyboardType="decimal-pad" placeholder="0.00"
          placeholderTextColor={colors.textMuted} style={[st.amountInput, { color: colors.text }]} accessibilityLabel="Amount" />
        {max !== undefined && max > 0 && (
          <TouchableOpacity onPress={() => onChange(max.toFixed(2))} style={[st.maxBtn, { backgroundColor: colors.primaryLight }]}>
            <Text style={{ color: colors.primary, fontWeight: "700", fontSize: 12 }}>MAX</Text>
          </TouchableOpacity>
        )}
      </View>
    </View>
  );
}

function TopUpNudge({ colors, router, text }: { colors: any; router: any; text: string }) {
  return (
    <View style={[st.notice, { backgroundColor: "#FEF3C7" }]}>
      <Ionicons name="wallet-outline" size={18} color="#B45309" />
      <Text style={[st.noticeText, { color: "#78350F" }]}>{text}</Text>
      <TouchableOpacity onPress={() => router.push("/(screens)/topup" as any)}><Text style={{ color: "#B45309", fontWeight: "800" }}>Top up</Text></TouchableOpacity>
    </View>
  );
}

function Done({ colors, title, lines, onAgain, router }: { colors: any; title: string; lines: string[]; onAgain: () => void; router: any }) {
  return (
    <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border, alignItems: "center", paddingVertical: 28 }]}>
      <View style={st.doneIcon}><Ionicons name="checkmark" size={34} color="#fff" /></View>
      <Text style={[st.doneTitle, { color: colors.text }]}>{title}</Text>
      {lines.map((l) => <Text key={l} style={[st.muted, { color: colors.textMuted, textAlign: "center" }]}>{l}</Text>)}
      <View style={[st.btnRow, { marginTop: 8 }]}>
        <TouchableOpacity style={[st.btn, st.btnGhost, { borderColor: colors.border }]} onPress={() => router.push("/(tabs)" as any)}>
          <Text style={{ color: colors.text, fontWeight: "700" }}>Home</Text>
        </TouchableOpacity>
        <TouchableOpacity style={[st.btn, { backgroundColor: colors.primary }]} onPress={onAgain}>
          <Text style={st.btnText}>Do another</Text>
        </TouchableOpacity>
      </View>
    </View>
  );
}

/* ─── Between my wallets ───────────────────────────────────────────────── */

function BetweenWallets({ wallets, colors, router }: { wallets: Wallet[]; colors: any; router: any }) {
  // Your wallets are the LB (local) and IB (USD card) wallets: moving between them is "Move money".
  const lb: any = wallets.find((w: any) => w.walletType === "local_sub");
  const ib: any = wallets.find((w: any) => w.walletType === "core_usd");
  return (
    <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <Text style={[st.label, { color: colors.text }]}>Your wallets</Text>
      {lb && <Row k={`LB · ${lb.currency} (local)`} v={money(lb.currency, lb.balance)} colors={colors} />}
      {ib && <Row k="IB · USD (card & global)" v={money("USD", ib.balance)} colors={colors} />}
      <Text style={[st.muted, { color: colors.textMuted }]}>
        Move money between your local and USD card wallets at the live rate. The fee is shown before you confirm.
      </Text>
      <TouchableOpacity style={[st.btn, { backgroundColor: colors.primary }]} onPress={() => router.push("/(screens)/swap" as any)}>
        <Text style={st.btnText}>Move money LB ⇄ IB</Text>
      </TouchableOpacity>
    </View>
  );
}

function Row({ k, v, colors, strong }: { k: string; v: string; colors: any; strong?: boolean }) {
  return (
    <View style={st.kv}>
      <Text style={[st.muted, { color: colors.textMuted }]}>{k}</Text>
      <Text style={[strong ? st.label : st.muted, { color: colors.text }]}>{v}</Text>
    </View>
  );
}

/* ─── Withdraw ──────────────────────────────────────────────────────────── */

const MIN_WITHDRAW = 50;

function Withdraw({ wallets, colors, router }: { wallets: Wallet[]; colors: any; router: any }) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const options = useQuery({ queryKey: ["yc-options"], queryFn: ycOptions, staleTime: 60_000 });
  const eligible = useMemo(() => wallets.filter((w: any) => w.walletType === "local_sub" || w.walletType === "core_usd"), [wallets]);
  const [walletId, setWalletId] = useState("");
  const [amount, setAmount] = useState("");
  const [channel, setChannel] = useState<"bank" | "momo">("bank");
  const [networkId, setNetworkId] = useState<string | null>(null);
  const [accountNumber, setAccountNumber] = useState("");
  const [accountName, setAccountName] = useState("");
  const [quote, setQuote] = useState<YcWithdrawQuote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [askPin, setAskPin] = useState(false);
  const [done, setDone] = useState<string[] | null>(null);

  useEffect(() => {
    if (!walletId && eligible.length) setWalletId((eligible.find((w: any) => w.walletType === "local_sub") ?? eligible[0]).id);
  }, [eligible.length]);
  useEffect(() => {
    savedBank().then((b) => { if (b) { setNetworkId(b.bankId); setAccountNumber(b.accountNumber); setAccountName(b.accountName); } });
  }, []);
  useEffect(() => {
    setQuote(null); setQuoteError(null);
    const n = Number(amount);
    if (!walletId || !(n >= MIN_WITHDRAW)) return;
    const t = setTimeout(() => ycWithdrawQuote(walletId, n.toFixed(2)).then(setQuote).catch((e) => setQuoteError(e.message)), 400);
    return () => clearTimeout(t);
  }, [walletId, amount]);

  const o = options.data;
  if (options.isLoading) return <ActivityIndicator color={colors.primary} style={{ marginTop: 30 }} />;
  if (!o?.available) {
    return (
      <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <View style={[st.navIcon, { backgroundColor: colors.primaryLight }]}><Ionicons name="time-outline" size={22} color={colors.primary} /></View>
        <Text style={[st.label, { color: colors.text }]}>Bank withdrawals are switching on soon</Text>
        <Text style={[st.muted, { color: colors.textMuted }]}>
          We are connecting a banking partner in your country. Your money is safe in your wallet, and you can still spend it
          with your Visa card, pay by QR, or send it to anyone on BukkaPay.
        </Text>
        <TouchableOpacity style={[st.btn, { backgroundColor: colors.primary }]} onPress={() => options.refetch()}><Text style={st.btnText}>Check again</Text></TouchableOpacity>
      </View>
    );
  }
  if (done) return <Done colors={colors} title="Withdrawal on its way" lines={done} onAgain={() => { setDone(null); setAmount(""); }} router={router} />;

  const local = o.currency ?? "ZAR";
  const hasMomo = o.channels.some((c) => c.rampType === "withdraw" && c.channelType === "momo");
  const networks = o.networks.filter((n) => n.channelType === channel);
  const network = networks.find((n) => n.id === networkId);
  const wallet: any = eligible.find((w) => w.id === walletId);
  const ready = !!quote && !!network && accountNumber.trim().length >= 6 && accountName.trim().length >= 2;

  const submit = async (pin: string) => {
    if (!quote || !network) return;
    const r = await ycWithdraw({ walletId, amount: Number(amount).toFixed(2), channel, accountNumber: accountNumber.trim(),
                                 accountName: accountName.trim(), networkId: network.id, bankName: network.name, pin });
    setAskPin(false);
    rememberBank({ bankId: network.id, bankName: network.name, accountNumber: accountNumber.trim(), accountName: accountName.trim(), accountType: "savings" });
    qc.invalidateQueries({ queryKey: ["cards"] });
    qc.invalidateQueries({ queryKey: ["transactions"] });
    setDone([`${money(r.payoutCurrency, r.payoutAmount)} to ${accountName.trim()} (${network.name} ••${accountNumber.trim().slice(-4)})`,
             `Taken from your wallet: ${money(quote.walletCurrency, r.debited)} including the ${money(quote.walletCurrency, r.fee)} fee`,
             `Reference ${r.reference}. We will notify you when it lands.`]);
    toast({ title: "Withdrawal submitted", description: `Ref ${r.reference}` });
  };

  return (
    <View style={[st.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <WalletPicker label="From wallet" wallets={eligible} value={walletId} onChange={setWalletId} colors={colors} />
      <Text style={[st.label, { color: colors.text }]}>Amount to receive ({local})</Text>
      <AmountField value={amount} onChange={setAmount} currency={local} colors={colors} />
      {quoteError && <Text style={{ color: "#DC2626" }}>{quoteError}</Text>}
      {quote && (
        <View style={{ gap: 4 }}>
          {quote.rate && <Row k="Rate" v={`$1 = ${local} ${quote.rate}`} colors={colors} />}
          <Row k="Fee" v={money(quote.walletCurrency, quote.fee)} colors={colors} />
          <Row k="Taken from your wallet" v={money(quote.walletCurrency, quote.total)} colors={colors} strong />
          {wallet && Number(wallet.balance) < Number(quote.total) && <Text style={{ color: "#DC2626" }}>Not enough in this wallet</Text>}
        </View>
      )}
      {hasMomo && (
        <View style={{ flexDirection: "row", gap: 8 }}>
          {(["bank", "momo"] as const).map((c) => (
            <TouchableOpacity key={c} onPress={() => { setChannel(c); setNetworkId(null); }}
              style={{ borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8,
                       borderColor: channel === c ? colors.primary : colors.border, backgroundColor: channel === c ? colors.primary : "transparent" }}>
              <Text style={{ color: channel === c ? "#fff" : colors.text }}>{c === "bank" ? "Bank account" : "Mobile money"}</Text>
            </TouchableOpacity>
          ))}
        </View>
      )}
      <Text style={[st.label, { color: colors.text }]}>{channel === "bank" ? "Bank" : "Network"}</Text>
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
        {networks.map((n) => (
          <TouchableOpacity key={n.id} onPress={() => setNetworkId(n.id)}
            style={{ borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 8,
                     borderColor: networkId === n.id ? colors.primary : colors.border, backgroundColor: networkId === n.id ? colors.primary : "transparent" }}>
            <Text style={{ color: networkId === n.id ? "#fff" : colors.text }}>{n.name}</Text>
          </TouchableOpacity>
        ))}
      </View>
      <TextInput value={accountNumber} onChangeText={(t) => setAccountNumber(t.replace(/[^0-9]/g, ""))} keyboardType="number-pad"
        placeholder={channel === "bank" ? "Account number" : "Mobile money number"} placeholderTextColor={colors.textMuted}
        style={{ borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, color: colors.text, borderColor: colors.border }} />
      <TextInput value={accountName} onChangeText={setAccountName} placeholder="Account holder name" placeholderTextColor={colors.textMuted}
        style={{ borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, color: colors.text, borderColor: colors.border }} />
      <TouchableOpacity disabled={!ready} onPress={() => setAskPin(true)} style={[st.btn, { backgroundColor: colors.primary, opacity: ready ? 1 : 0.5 }]}>
        <Text style={st.btnText}>Withdraw</Text>
      </TouchableOpacity>
      <Text style={[st.muted, { color: colors.textMuted }]}>Paid by Yellow Card to {local} bank or mobile money accounts. Minimum {money(local, MIN_WITHDRAW)}.</Text>
      <PinPrompt visible={askPin} title="Confirm withdrawal" subtitle={quote ? `${money(local, Number(amount))} · ${money(quote.walletCurrency, quote.total)} from your wallet` : undefined}
        onCancel={() => setAskPin(false)} onSubmit={submit} />
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  content: { paddingHorizontal: 20, paddingBottom: 120, gap: 16 },
  header: { paddingTop: Platform.OS === "ios" ? 56 : 44 },
  title: { fontSize: 26, fontWeight: "800" },
  subtitle: { fontSize: 14, marginTop: 2 },
  segment: { flexDirection: "row", borderWidth: 1, borderRadius: 14, padding: 4, gap: 4 },
  segBtn: { flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, paddingVertical: 10, borderRadius: 10 },
  segText: { fontWeight: "700", fontSize: 13 },
  panel: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 12 },
  navRow: { flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 12 },
  navIcon: { width: 42, height: 42, borderRadius: 13, alignItems: "center", justifyContent: "center" },
  label: { fontSize: 15, fontWeight: "700" },
  muted: { fontSize: 13, lineHeight: 18 },
  fieldLabel: { fontSize: 11, fontWeight: "800", letterSpacing: 0.8 },
  walletChip: { width: 140, borderWidth: 1.5, borderRadius: 14, padding: 12, gap: 2 },
  chipCcy: { fontSize: 11, fontWeight: "800", letterSpacing: 0.6 },
  chipTitle: { fontSize: 14, fontWeight: "600" },
  chipBal: { fontSize: 15, fontWeight: "800", marginTop: 4 },
  arrowRow: { alignItems: "center" },
  arrow: { width: 34, height: 34, borderRadius: 17, alignItems: "center", justifyContent: "center" },
  amountBox: { flexDirection: "row", alignItems: "center", borderWidth: 1, borderRadius: 14, paddingHorizontal: 14, gap: 6 },
  amountSym: { fontSize: 22, fontWeight: "700" },
  amountInput: { flex: 1, fontSize: 28, fontWeight: "800", paddingVertical: 12 },
  maxBtn: { borderRadius: 8, paddingHorizontal: 10, paddingVertical: 6 },
  quote: { borderRadius: 12, padding: 12, gap: 6 },
  kv: { flexDirection: "row", justifyContent: "space-between", gap: 10 },
  notice: { flexDirection: "row", alignItems: "center", gap: 10, borderRadius: 14, padding: 12 },
  noticeText: { flex: 1, fontSize: 13, lineHeight: 18 },
  btn: { borderRadius: 14, paddingVertical: 15, alignItems: "center", flex: 1 },
  btnRow: { flexDirection: "row", gap: 10, alignSelf: "stretch" },
  btnGhost: { borderWidth: 1 },
  btnText: { color: "#fff", fontWeight: "800", fontSize: 15 },
  doneIcon: { width: 64, height: 64, borderRadius: 32, backgroundColor: "#16A34A", alignItems: "center", justifyContent: "center", marginBottom: 6 },
  doneTitle: { fontSize: 20, fontWeight: "800" },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, fontSize: 15 },
  selectRow: { flexDirection: "row", alignItems: "center", gap: 10 },
  bankList: { borderWidth: 1, borderRadius: 12, maxHeight: 260, overflow: "hidden" },
  bankRow: { flexDirection: "row", justifyContent: "space-between", paddingHorizontal: 14, paddingVertical: 12 },
  typeRow: { flexDirection: "row", gap: 8 },
  typeChip: { flex: 1, borderWidth: 1, borderRadius: 10, paddingVertical: 9, alignItems: "center" },
});
