/**
 * My Subscriptions: active, trial, payment-due, cancelled and expired subscriptions; next payment,
 * invoices and the authorisation given. Cancel stops every future payment at once (access runs to
 * the end of the paid period); plan changes apply from the next renewal with a new authorisation.
 */
import { useState } from "react";
import { ActivityIndicator, RefreshControl, ScrollView, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  cancelSubscription, changeSubscriptionPlan, money, mySubscriptions, retrySubscription, subscriptionDetail,
  type Subscription,
} from "../lib/commerce";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";
const STATUS: Record<string, { label: string; color: string; order: number }> = {
  past_due: { label: "Payment failed", color: "#DC2626", order: 0 },
  trialing: { label: "Free trial", color: "#0EA5E9", order: 1 },
  active: { label: "Active", color: "#16A34A", order: 2 },
  cancelled: { label: "Cancelled", color: "#64748B", order: 3 },
  expired: { label: "Ended", color: "#64748B", order: 4 },
};
const d = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : "—");

export default function Subscriptions() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { colors } = useTheme();
  const list = useQuery({ queryKey: ["subscriptions"], queryFn: mySubscriptions });
  const [openId, setOpenId] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["subscription", openId], queryFn: () => subscriptionDetail(openId!), enabled: !!openId });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; error?: boolean } | null>(null);
  const [confirm, setConfirm] = useState<null | { kind: "cancel" } | { kind: "plan"; planId: string; label: string }>(null);

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["subscriptions"] });
    queryClient.invalidateQueries({ queryKey: ["subscription", openId] });
    queryClient.invalidateQueries({ queryKey: ["cards"] });
  };
  const act = async (fn: () => Promise<any>, ok: string) => {
    setBusy(true); setMsg(null);
    try { await fn(); setMsg({ text: ok }); refresh(); } catch (e: any) { setMsg({ text: e?.message || "That didn't work.", error: true }); }
    finally { setBusy(false); setConfirm(null); }
  };

  const subs = [...(list.data ?? [])].sort((a, b) => (STATUS[a.status]?.order ?? 9) - (STATUS[b.status]?.order ?? 9));
  const upcoming = subs.filter((s) => ["active", "trialing"].includes(s.status) && !s.cancelAtPeriodEnd && s.nextBillingAt)
    .sort((a, b) => a.nextBillingAt!.localeCompare(b.nextBillingAt!))[0];

  const card = (s: Subscription) => {
    const st = STATUS[s.status] ?? { label: s.status, color: colors.textMuted };
    const open = openId === s.id;
    const x = open ? detail.data : undefined;
    return (
      <View key={s.id} style={[styles.card, { backgroundColor: colors.card, borderColor: s.status === "past_due" ? "#DC2626" : colors.border }]}>
        <TouchableOpacity onPress={() => { setOpenId(open ? null : s.id); setMsg(null); setConfirm(null); }} accessibilityRole="button" style={styles.rowTop}>
          <View style={{ flex: 1 }}>
            <Text style={[styles.name, { color: colors.text }]} numberOfLines={1}>{s.productName}</Text>
            <Text style={{ color: colors.textMuted, fontSize: 12 }}>{s.merchantName} · {s.planName}</Text>
            <Text style={{ color: st.color, fontSize: 12, fontWeight: "700", marginTop: 2 }}>
              {st.label}{s.cancelAtPeriodEnd && s.status === "active" ? ` · ends ${d(s.currentPeriodEnd)}` : ""}
            </Text>
          </View>
          <View style={{ alignItems: "flex-end" }}>
            <Text style={{ color: colors.text, fontWeight: "800" }}>{money(s.amount, s.currency)}</Text>
            <Text style={{ color: colors.textMuted, fontSize: 12 }}>{s.every}</Text>
          </View>
        </TouchableOpacity>

        {open && (detail.isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 10 }} /> : x && (
          <View style={[styles.detail, { borderTopColor: colors.border }]}>
            <Info k="Next payment" v={x.status === "trialing" ? `${d(x.trialEnd)} (trial ends)` : x.cancelAtPeriodEnd ? "None — cancelled" : d(x.nextBillingAt)} />
            <Info k="Current period" v={`until ${d(x.currentPeriodEnd)}`} />
            <Info k="Paid from" v={`${x.currency} wallet`} />
            {x.status === "past_due" && <Text style={{ color: "#DC2626", marginTop: 6 }}>
              We couldn't take the last payment. Top up your {x.currency} wallet and retry; it ends on {d(x.graceUntil)} if unpaid.</Text>}
            {x.pendingPlanId && <Text style={{ color: colors.textMuted, marginTop: 6 }}>Your new plan starts at the next renewal.</Text>}

            {x.invoices.length > 0 && <Text style={[styles.label, { color: colors.text }]}>Invoices</Text>}
            {x.invoices.map((i) => (
              <View key={i.id} style={styles.invoice}>
                <Text style={{ color: colors.text, flex: 1 }}>{i.number} · {d(i.periodStart)}</Text>
                <Text style={{ color: i.status === "paid" ? "#16A34A" : i.status === "open" ? "#B45309" : colors.textMuted, fontWeight: "700" }}>
                  {money(i.amount, i.currency)} · {i.status}</Text>
              </View>
            ))}

            {x.mandate && <>
              <Text style={[styles.label, { color: colors.text }]}>Your authorisation</Text>
              <Text style={{ color: colors.textMuted, fontSize: 13, lineHeight: 18 }}>{x.mandate.wording}</Text>
              <Text style={{ color: colors.textMuted, fontSize: 12 }}>Given {d(x.mandate.acceptedAt)}{x.mandate.revokedAt ? ` · withdrawn ${d(x.mandate.revokedAt)}` : ""}</Text>
            </>}

            {["active", "trialing"].includes(x.status) && !x.cancelAtPeriodEnd && x.plans.filter((p) => p.id !== x.planId).length > 0 && <>
              <Text style={[styles.label, { color: colors.text }]}>Change plan</Text>
              {x.plans.filter((p) => p.id !== x.planId).map((p) => (
                <TouchableOpacity key={p.id} disabled={busy} onPress={() => setConfirm({ kind: "plan", planId: p.id, label: `${p.name} · ${money(p.price, p.currency)} ${p.every}` })}
                  style={[styles.planBtn, { borderColor: colors.border }]}>
                  <Text style={{ color: colors.text, fontWeight: "600" }}>{p.name}</Text>
                  <Text style={{ color: colors.textMuted }}>{money(p.price, p.currency)} {p.every}</Text>
                </TouchableOpacity>
              ))}
            </>}

            {confirm?.kind === "plan" && (
              <View style={[styles.confirm, { borderColor: PRIMARY }]}>
                <Text style={{ color: colors.text }}>From your next renewal ({d(x.currentPeriodEnd)}) BukkaPay will take {confirm.label} from your {x.currency} wallet until you cancel. Do you authorise this?</Text>
                <View style={styles.actions}>
                  <Btn label="I authorise" onPress={() => act(() => changeSubscriptionPlan(x.id, confirm.planId), "Plan change scheduled.")} busy={busy} />
                  <Btn label="Back" ghost onPress={() => setConfirm(null)} />
                </View>
              </View>
            )}
            {confirm?.kind === "cancel" && (
              <View style={[styles.confirm, { borderColor: "#DC2626" }]}>
                <Text style={{ color: colors.text }}>
                  {x.status === "active" ? `No more payments will be taken. You keep access until ${d(x.currentPeriodEnd)} under the merchant's terms.` : "This ends the subscription now. No payment will be taken."}
                </Text>
                <View style={styles.actions}>
                  <Btn label="Cancel subscription" danger onPress={() => act(() => cancelSubscription(x.id), "Cancelled. No further payments will be taken.")} busy={busy} />
                  <Btn label="Keep it" ghost onPress={() => setConfirm(null)} />
                </View>
              </View>
            )}
            {!!msg && <Text style={{ color: msg.error ? "#DC2626" : "#16A34A", marginTop: 6 }}>{msg.text}</Text>}
            {!confirm && <View style={styles.actions}>
              {x.status === "past_due" && <Btn label="Retry payment" busy={busy} onPress={() => act(async () => {
                const r = await retrySubscription(x.id);
                if (r.outcome !== "renewed") throw new Error("Still couldn't take the payment. Top up and try again.");
              }, "Paid. Your subscription is active again.")} />}
              {["active", "trialing", "past_due"].includes(x.status) && !x.cancelAtPeriodEnd && <Btn label="Cancel" ghost onPress={() => setConfirm({ kind: "cancel" })} />}
            </View>}
          </View>
        ))}
      </View>
    );
  };

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={[styles.header, { borderBottomColor: colors.border }]}>
        <TouchableOpacity onPress={() => router.back()} style={styles.iconBtn} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color={colors.text} /></TouchableOpacity>
        <Text style={[styles.title, { color: colors.text }]}>My Subscriptions</Text>
        <View style={{ width: 40 }} />
      </View>
      <ScrollView contentContainerStyle={styles.content} refreshControl={<RefreshControl refreshing={list.isRefetching} onRefresh={() => list.refetch()} tintColor={PRIMARY} />}>
        {upcoming && (
          <View style={[styles.banner, { backgroundColor: colors.surface }]}>
            <Ionicons name="calendar-outline" size={20} color={PRIMARY} />
            <Text style={{ color: colors.text, flex: 1 }}>Next: {upcoming.productName} · {money(upcoming.amount, upcoming.currency)} on {d(upcoming.nextBillingAt)}</Text>
          </View>
        )}
        {list.isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 50 }} /> :
         subs.length === 0 ? (
          <View style={styles.empty}><Ionicons name="repeat-outline" size={40} color={colors.textMuted} />
            <Text style={{ color: colors.textMuted, textAlign: "center" }}>No subscriptions yet. Subscribe to software and services in the marketplace.</Text>
            <TouchableOpacity style={[styles.btn]} onPress={() => router.push("/(screens)/marketplace" as any)}><Text style={styles.btnText}>Browse the marketplace</Text></TouchableOpacity>
          </View>) : subs.map(card)}
      </ScrollView>
    </View>
  );
}

function Info({ k, v }: { k: string; v: string }) {
  const { colors } = useTheme();
  return <View style={styles.info}><Text style={{ color: colors.textMuted }}>{k}</Text><Text style={{ color: colors.text, fontWeight: "600" }}>{v}</Text></View>;
}

function Btn({ label, onPress, busy, ghost, danger }: { label: string; onPress: () => void; busy?: boolean; ghost?: boolean; danger?: boolean }) {
  const { colors } = useTheme();
  return (
    <TouchableOpacity onPress={onPress} disabled={busy} accessibilityRole="button"
      style={[styles.btn, ghost && { backgroundColor: "transparent", borderWidth: 1, borderColor: colors.border }, danger && { backgroundColor: "#DC2626" }, busy && { opacity: 0.6 }]}>
      {busy ? <ActivityIndicator color="#fff" /> : <Text style={[styles.btnText, ghost && { color: colors.text }]}>{label}</Text>}
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 12, paddingTop: 56, paddingBottom: 12, borderBottomWidth: 1 },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 18, fontWeight: "700" },
  content: { padding: 16, paddingBottom: 48, gap: 10 },
  banner: { flexDirection: "row", alignItems: "center", gap: 10, padding: 12, borderRadius: 14 },
  card: { borderWidth: 1, borderRadius: 16, padding: 14 },
  rowTop: { flexDirection: "row", gap: 12, alignItems: "center" },
  name: { fontSize: 15, fontWeight: "700" },
  detail: { borderTopWidth: 1, marginTop: 12, paddingTop: 10, gap: 4 },
  info: { flexDirection: "row", justifyContent: "space-between", paddingVertical: 2 },
  label: { fontWeight: "800", fontSize: 13, marginTop: 10 },
  invoice: { flexDirection: "row", gap: 8, paddingVertical: 3 },
  planBtn: { borderWidth: 1, borderRadius: 12, padding: 10, flexDirection: "row", justifyContent: "space-between", marginTop: 4 },
  confirm: { borderWidth: 1.5, borderRadius: 12, padding: 12, marginTop: 10, gap: 8 },
  actions: { flexDirection: "row", gap: 10, marginTop: 10, flexWrap: "wrap" },
  btn: { backgroundColor: PRIMARY, borderRadius: 12, paddingHorizontal: 16, paddingVertical: 11, alignItems: "center" },
  btnText: { color: "#fff", fontWeight: "700" },
  empty: { alignItems: "center", gap: 12, marginTop: 50, paddingHorizontal: 20 },
});
