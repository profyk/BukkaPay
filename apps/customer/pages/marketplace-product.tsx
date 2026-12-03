/**
 * Product page and checkout. Before paying the customer sees price, fees, taxes, total today, renewal
 * terms, refund policy, merchant details and (for subscriptions) the exact authorisation they accept.
 * The server decides whether checkout is allowed on this platform and charges only with the PIN.
 */
import { useMemo, useState } from "react";
import { ActivityIndicator, Image, Linking, ScrollView, StyleSheet, Switch, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import PinPrompt from "../components/PinPrompt";
import { checkout, checkoutPreview, everyLabel, money, productDetail, type ApiError, type Order, type Subscription } from "../lib/commerce";
import { newIdempotencyKey } from "../lib/api";
import { useTheme } from "../lib/ThemeContext";
import { Unavailable } from "./marketplace";

const PRIMARY = "#7C3AED";
const GREEN = "#10B981";

export default function MarketplaceProduct() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { colors } = useTheme();
  const product = useQuery({ queryKey: ["market-product", id], queryFn: () => productDetail(String(id)), enabled: !!id, retry: false });
  const [planId, setPlanId] = useState<string | null>(null);
  const [walletId, setWalletId] = useState<string | undefined>(undefined);
  const [stage, setStage] = useState<"view" | "checkout" | "done">("view");
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [acceptMandate, setAcceptMandate] = useState(false);
  const [pinOpen, setPinOpen] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ order: Order | null; subscription: Subscription | null } | null>(null);
  const key = useMemo(() => newIdempotencyKey(), [planId, stage === "checkout"]);

  const p = product.data;
  const plan = p?.plans.find((x) => x.id === planId) ?? p?.plans[0];
  const preview = useQuery({
    queryKey: ["market-preview", plan?.id, walletId], enabled: stage === "checkout" && !!plan,
    queryFn: () => checkoutPreview(plan!.id, walletId), retry: false,
  });

  const pay = async (pin: string) => {
    if (!plan || !preview.data) return;
    setError("");
    const wallet = walletId ?? preview.data.wallets[0]?.id;
    try {
      const r = await checkout({ planId: plan.id, walletId: wallet!, pin, acceptTerms, acceptMandate }, key);
      setResult(r);
      setPinOpen(false);
      setStage("done");
      queryClient.invalidateQueries({ queryKey: ["cards"] });
      queryClient.invalidateQueries({ queryKey: ["market-orders"] });
      queryClient.invalidateQueries({ queryKey: ["subscriptions"] });
    } catch (e: any) {
      setPinOpen(false);
      setError(e?.message || "Payment failed. Nothing was charged.");
    }
  };

  const header = (title: string, back: () => void) => (
    <View style={[styles.header, { borderBottomColor: colors.border }]}>
      <TouchableOpacity onPress={back} style={styles.iconBtn} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color={colors.text} /></TouchableOpacity>
      <Text style={[styles.title, { color: colors.text }]} numberOfLines={1}>{title}</Text>
      <View style={{ width: 40 }} />
    </View>
  );

  if (product.isLoading) return <View style={[styles.container, { backgroundColor: colors.background }]}>{header("", () => router.back())}<ActivityIndicator color={PRIMARY} style={{ marginTop: 60 }} /></View>;
  if (product.error || !p) return <View style={[styles.container, { backgroundColor: colors.background }]}>{header("Product", () => router.back())}<Unavailable error={(product.error as ApiError) || Object.assign(new Error("Product not found"), { status: 404 })} /></View>;

  // ── Done ───────────────────────────────────────────────────────────────
  if (stage === "done" && result) {
    const sub = result.subscription;
    const order = result.order;
    return (
      <View style={[styles.container, { backgroundColor: colors.background }]}>
        {header("Done", () => router.replace("/(screens)/marketplace" as any))}
        <ScrollView contentContainerStyle={[styles.content, { alignItems: "center" }]}>
          <View style={styles.successIcon}><Ionicons name="checkmark" size={40} color="#fff" /></View>
          <Text style={[styles.h1, { color: colors.text, textAlign: "center" }]}>
            {sub ? (sub.status === "trialing" ? "Your free trial has started" : "You're subscribed") : "Purchase successful"}
          </Text>
          {order && <Text style={[styles.muted, { color: colors.textMuted }]}>Receipt {order.reference} · {money(order.amount, order.currency)}</Text>}
          {sub && <Text style={[styles.muted, { color: colors.textMuted, textAlign: "center" }]}>
            {money(sub.amount, sub.currency)} {sub.every}{sub.nextBillingAt ? ` · next payment ${new Date(sub.nextBillingAt).toLocaleDateString()}` : ""}
          </Text>}
          <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border, alignSelf: "stretch" }]}>
            <Text style={[styles.label, { color: colors.text }]}>How you get it</Text>
            {order?.delivery ? (
              /^https:\/\//.test(order.delivery)
                ? <TouchableOpacity onPress={() => Linking.openURL(order.delivery!)}><Text style={{ color: PRIMARY, fontWeight: "700" }}>{order.delivery}</Text></TouchableOpacity>
                : <Text selectable style={{ color: colors.text }}>{order.delivery}</Text>
            ) : (
              <Text style={{ color: colors.textMuted }}>
                {sub?.status === "trialing" ? `${p.seller.name} gives you access now; your first payment is taken after the trial.` :
                  `${p.seller.name} will deliver it shortly. You'll find it under My purchases; support: ${p.seller.supportEmail}.`}
              </Text>
            )}
          </View>
          <TouchableOpacity style={[styles.btn, { alignSelf: "stretch" }]} onPress={() => router.push((sub ? "/(screens)/subscriptions" : "/(screens)/marketplace-orders") as any)}>
            <Text style={styles.btnText}>{sub ? "My Subscriptions" : "My purchases"}</Text>
          </TouchableOpacity>
        </ScrollView>
      </View>
    );
  }

  // ── Checkout ───────────────────────────────────────────────────────────
  if (stage === "checkout" && plan) {
    const pv = preview.data;
    const ready = !!pv?.canPay && acceptTerms && (!pv.recurring || acceptMandate);
    return (
      <View style={[styles.container, { backgroundColor: colors.background }]}>
        {header("Checkout", () => { setStage("view"); setError(""); })}
        {preview.isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 60 }} /> :
         preview.error ? <Unavailable error={preview.error as ApiError} /> : pv && (
          <ScrollView contentContainerStyle={styles.content}>
            <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Text style={[styles.h2, { color: colors.text }]}>{pv.product.name} · {pv.plan.name}</Text>
              <Text style={[styles.muted, { color: colors.textMuted }]}>Sold by {pv.merchant.name} ({pv.merchant.legalName}) · {pv.merchant.supportEmail}</Text>
              <Line k="Price" v={`${money(pv.price, pv.currency)} ${everyLabel(pv.plan.interval, pv.plan.intervalCount)}`} />
              <Line k="Fees" v={money(pv.fees, pv.currency)} />
              <Line k="Taxes" v={pv.taxes} />
              {pv.trialDays > 0 && <Line k="Free trial" v={`${pv.trialDays} days`} />}
              <Line k="Total today" v={money(pv.totalToday, pv.currency)} bold />
              {pv.recurring && <Line k="Then" v={`${money(pv.price, pv.currency)} ${pv.every}, until you cancel`} />}
            </View>

            <Text style={[styles.label, { color: colors.text, marginTop: 16 }]}>Pay from</Text>
            {pv.wallets.length === 0 ? <Text style={{ color: "#DC2626" }}>{pv.reason}</Text> : pv.wallets.map((w) => {
              const on = (walletId ?? pv.wallets[0].id) === w.id;
              return (
                <TouchableOpacity key={w.id} onPress={() => setWalletId(w.id)} accessibilityRole="radio" accessibilityState={{ selected: on }}
                  style={[styles.wallet, { borderColor: on ? PRIMARY : colors.border, backgroundColor: colors.card }]}>
                  <Ionicons name={on ? "radio-button-on" : "radio-button-off"} size={20} color={on ? PRIMARY : colors.textMuted} />
                  <Text style={{ color: colors.text, flex: 1, fontWeight: "600" }}>{w.type === "core_usd" ? "IB wallet" : w.type === "local_sub" ? "LB wallet" : "Wallet"} · {w.currency}</Text>
                  <Text style={{ color: colors.textMuted }}>{money(w.balance, w.currency)}</Text>
                </TouchableOpacity>
              );
            })}

            <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Text style={[styles.label, { color: colors.text }]}>Refund policy</Text>
              <Text style={{ color: colors.textMuted, lineHeight: 20 }}>{pv.refundPolicy}{pv.refundDays ? ` (within ${pv.refundDays} days)` : ""}</Text>
              {pv.termsUrl && <TouchableOpacity onPress={() => Linking.openURL(pv.termsUrl!)}><Text style={{ color: PRIMARY, marginTop: 6, fontWeight: "600" }}>Read the terms</Text></TouchableOpacity>}
              <Toggle value={acceptTerms} onChange={setAcceptTerms} label="I accept the product's terms and refund policy" />
            </View>

            {pv.recurring && pv.mandate && (
              <View style={[styles.card, { backgroundColor: colors.card, borderColor: PRIMARY }]}>
                <Text style={[styles.label, { color: colors.text }]}>Recurring payment authorisation</Text>
                <Text style={{ color: colors.text, lineHeight: 20 }}>{pv.mandate}</Text>
                <Toggle value={acceptMandate} onChange={setAcceptMandate} label="I authorise these recurring payments" />
              </View>
            )}

            {!!error && <Text style={styles.error}>{error}</Text>}
            <TouchableOpacity style={[styles.btn, !ready && { opacity: 0.45 }]} disabled={!ready} onPress={() => setPinOpen(true)}>
              <Text style={styles.btnText}>{pv.recurring ? (pv.trialDays ? "Start free trial" : `Subscribe · ${money(pv.totalToday, pv.currency)}`) : `Pay ${money(pv.totalToday, pv.currency)}`}</Text>
            </TouchableOpacity>
            <Text style={[styles.small, { color: colors.textMuted }]}>Paid from your BukkaPay wallet. Confirmed with your PIN.</Text>
          </ScrollView>
        )}
        <PinPrompt visible={pinOpen} title="Confirm payment" subtitle={plan ? `${money(plan.price, plan.currency)} to ${p.seller.name}` : undefined}
          onCancel={() => setPinOpen(false)} onSubmit={pay} />
      </View>
    );
  }

  // ── Product ────────────────────────────────────────────────────────────
  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      {header(p.name, () => router.back())}
      <ScrollView contentContainerStyle={styles.content}>
        <View style={{ flexDirection: "row", gap: 14, alignItems: "center" }}>
          <View style={[styles.logo, { backgroundColor: colors.surface }]}>
            {p.logoUrl ? <Image source={{ uri: p.logoUrl }} style={styles.logo} /> : <Ionicons name="cube-outline" size={32} color={PRIMARY} />}
          </View>
          <View style={{ flex: 1 }}>
            <Text style={[styles.h1, { color: colors.text }]}>{p.name}</Text>
            <Text style={{ color: colors.textMuted }}>{p.seller.name}{p.category ? ` · ${p.category.name}` : ""}</Text>
            {p.rating != null && <Text style={{ color: colors.textMuted, marginTop: 2 }}>★ {p.rating} · {p.reviews} review{p.reviews === 1 ? "" : "s"}</Text>}
          </View>
        </View>
        {p.tagline && <Text style={[styles.tagline, { color: colors.text }]}>{p.tagline}</Text>}

        <Text style={[styles.label, { color: colors.text, marginTop: 18 }]}>Choose a plan</Text>
        {p.plans.map((pl) => {
          const on = (plan?.id ?? "") === pl.id;
          return (
            <TouchableOpacity key={pl.id} onPress={() => setPlanId(pl.id)} accessibilityRole="radio" accessibilityState={{ selected: on }}
              style={[styles.plan, { borderColor: on ? PRIMARY : colors.border, backgroundColor: colors.card }]}>
              <View style={{ flex: 1 }}>
                <Text style={{ color: colors.text, fontWeight: "700" }}>{pl.name}</Text>
                {pl.description && <Text style={{ color: colors.textMuted, fontSize: 13 }}>{pl.description}</Text>}
                {pl.features.map((f) => <Text key={f} style={{ color: colors.textMuted, fontSize: 13 }}>• {f}</Text>)}
                {pl.trialDays > 0 && <Text style={{ color: GREEN, fontSize: 12, fontWeight: "700", marginTop: 2 }}>{pl.trialDays}-day free trial for new subscribers</Text>}
              </View>
              <Text style={{ color: colors.text, fontWeight: "800" }}>{money(pl.price, pl.currency)}<Text style={{ fontWeight: "400", fontSize: 12 }}> {everyLabel(pl.interval, pl.intervalCount)}</Text></Text>
            </TouchableOpacity>
          );
        })}

        {p.checkout.available ? (
          <TouchableOpacity style={[styles.btn, !plan && { opacity: 0.45 }]} disabled={!plan}
            onPress={() => { setAcceptTerms(false); setAcceptMandate(false); setError(""); setStage("checkout"); }}>
            <Text style={styles.btnText}>{p.type === "subscription" ? "Subscribe" : "Buy now"}</Text>
          </TouchableOpacity>
        ) : (
          <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <Text style={{ color: colors.text, fontWeight: "700" }}>Checkout isn't available here</Text>
            <Text style={{ color: colors.textMuted, marginTop: 4 }}>{p.checkout.message}</Text>
          </View>
        )}

        <Text style={[styles.label, { color: colors.text, marginTop: 20 }]}>About</Text>
        <Text style={{ color: colors.text, lineHeight: 21 }}>{p.description}</Text>
        <Text style={[styles.label, { color: colors.text, marginTop: 16 }]}>Refunds</Text>
        <Text style={{ color: colors.textMuted, lineHeight: 20 }}>{p.refundPolicy}</Text>
        <Text style={[styles.label, { color: colors.text, marginTop: 16 }]}>Seller</Text>
        <Text style={{ color: colors.text, fontWeight: "600" }}>{p.seller.name}</Text>
        {p.seller.about && <Text style={{ color: colors.textMuted }}>{p.seller.about}</Text>}
        <Text style={{ color: colors.textMuted }}>{p.seller.supportEmail}{p.seller.website ? ` · ${p.seller.website}` : ""}</Text>

        {p.reviewList.length > 0 && <Text style={[styles.label, { color: colors.text, marginTop: 16 }]}>Reviews</Text>}
        {p.reviewList.map((r, i) => (
          <View key={i} style={[styles.review, { borderColor: colors.border }]}>
            <Text style={{ color: colors.text, fontWeight: "600" }}>{"★".repeat(r.rating)}{"☆".repeat(5 - r.rating)} · {r.by}</Text>
            {r.comment && <Text style={{ color: colors.textMuted }}>{r.comment}</Text>}
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

function Line({ k, v, bold }: { k: string; v: string; bold?: boolean }) {
  const { colors } = useTheme();
  return (
    <View style={styles.line}>
      <Text style={{ color: colors.textMuted }}>{k}</Text>
      <Text style={{ color: colors.text, fontWeight: bold ? "800" : "600", flexShrink: 1, textAlign: "right" }}>{v}</Text>
    </View>
  );
}

function Toggle({ value, onChange, label }: { value: boolean; onChange: (v: boolean) => void; label: string }) {
  const { colors } = useTheme();
  return (
    <View style={styles.toggle}>
      <Switch value={value} onValueChange={onChange} trackColor={{ true: PRIMARY, false: colors.border }} accessibilityLabel={label} />
      <Text style={{ color: colors.text, flex: 1 }}>{label}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 12, paddingTop: 56, paddingBottom: 12, borderBottomWidth: 1 },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 17, fontWeight: "700", flex: 1, textAlign: "center" },
  content: { padding: 16, paddingBottom: 60, gap: 10 },
  logo: { width: 64, height: 64, borderRadius: 16, alignItems: "center", justifyContent: "center", overflow: "hidden" },
  h1: { fontSize: 20, fontWeight: "800" },
  h2: { fontSize: 16, fontWeight: "800" },
  tagline: { fontSize: 15, marginTop: 10, lineHeight: 21 },
  label: { fontSize: 14, fontWeight: "800", marginBottom: 4 },
  muted: { fontSize: 13, marginTop: 4 },
  small: { fontSize: 12, textAlign: "center" },
  plan: { flexDirection: "row", gap: 10, alignItems: "center", borderWidth: 1.5, borderRadius: 14, padding: 14 },
  card: { borderWidth: 1, borderRadius: 16, padding: 14, gap: 6, marginTop: 6 },
  line: { flexDirection: "row", justifyContent: "space-between", gap: 12, paddingVertical: 3 },
  wallet: { flexDirection: "row", alignItems: "center", gap: 10, borderWidth: 1.5, borderRadius: 12, padding: 12 },
  toggle: { flexDirection: "row", alignItems: "center", gap: 10, marginTop: 8 },
  btn: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, alignItems: "center", marginTop: 10 },
  btnText: { color: "#fff", fontWeight: "800", fontSize: 16 },
  error: { color: "#DC2626", textAlign: "center", marginTop: 6 },
  review: { borderTopWidth: 1, paddingVertical: 8 },
  successIcon: { width: 76, height: 76, borderRadius: 38, backgroundColor: GREEN, alignItems: "center", justifyContent: "center", marginTop: 20 },
});
