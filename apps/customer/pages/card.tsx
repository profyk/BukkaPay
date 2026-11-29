import { useEffect, useState } from "react";
import { View, Text, TouchableOpacity, ScrollView, StyleSheet, Platform, Switch, ActivityIndicator, Linking, Modal } from "react-native";
import * as Clipboard from "expo-clipboard";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useMutation, useQuery } from "@tanstack/react-query";
import WalletCard from "../components/WalletCard";
import PinPrompt from "../components/PinPrompt";
import {
  cardAuthorizations, fetchCards, fetchIssuedCard, freezeCard, removeCardFromWallet,
  replaceCard, requestWalletCard, revealCard, unfreezeCard, updateCardControls,
  type CardControls, type CardReveal, type IssuedCard, type WalletToken,
} from "../lib/api";
import { getCurrency } from "../lib/currency";
import { queryClient } from "../lib/queryClient";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import {
  activeToken, addToPhoneWallet, isSupported, openPhoneWallet, pendingToken, phoneWallet, TAP_STEPS, WALLET_NAME, type Support,
} from "../lib/tapToPay";

type PinAction =
  | { kind: "reveal" } | { kind: "unfreeze" } | { kind: "replace" }
  | { kind: "controls"; changes: Partial<CardControls> } | { kind: "wallet"; wallet: WalletToken["wallet"] };

const DECLINE_TEXT: Record<string, string> = {
  insufficient_funds: "Not enough balance", card_frozen: "Card was frozen", international_disabled: "International payments off",
  online_disabled: "Online payments off", contactless_disabled: "Tap to pay off", atm_disabled: "ATM withdrawals off",
  card_limit_exceeded: "Above your card limit", limit_exceeded: "Above your account limit",
  merchant_category_blocked: "Merchant type blocked", wallet_restricted: "Wallet restricted", account_restricted: "Account restricted",
  token_inactive: "Phone card removed or not active",
};

/** One wallet's Visa card: details, freeze, controls, phone wallet (tap to pay), activity. */
export default function CardScreen() {
  const router = useRouter();
  const { walletId } = useLocalSearchParams<{ walletId: string }>();
  const { colors } = useTheme();
  const { toast } = useToast();
  const [pinAction, setPinAction] = useState<PinAction | null>(null);
  const [revealed, setRevealed] = useState<CardReveal | null>(null);
  const [support, setSupport] = useState<Support | null>(null);
  const [tapOpen, setTapOpen] = useState(false);
  useEffect(() => { isSupported().then(setSupport); }, []);

  const { data: wallets } = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const wallet = (wallets || []).find((w: any) => w.id === walletId);
  const issuedId: string | undefined = wallet?.issuedCard?.id;
  const { data: card, isLoading } = useQuery({
    queryKey: ["issued-card", issuedId], queryFn: () => fetchIssuedCard(issuedId!), enabled: !!issuedId,
  });
  const { data: activity } = useQuery({
    queryKey: ["card-activity", issuedId], queryFn: () => cardAuthorizations(issuedId!), enabled: !!issuedId && card?.status !== "pending_kyc",
  });

  // Hide revealed details automatically when the issuer's session expires.
  useEffect(() => {
    if (!revealed) return;
    const ms = Math.max(5000, new Date(revealed.expiresAt).getTime() - Date.now());
    const t = setTimeout(() => setRevealed(null), ms);
    return () => clearTimeout(t);
  }, [revealed]);

  const refresh = (updated?: IssuedCard) => {
    if (updated) queryClient.setQueryData(["issued-card", updated.id], updated);
    queryClient.invalidateQueries({ queryKey: ["cards"] });
    queryClient.invalidateQueries({ queryKey: ["issued-card"] });
    queryClient.invalidateQueries({ queryKey: ["issued-cards"] });
  };
  const fail = (e: any) => toast({ title: "Couldn't update card", description: e?.message, variant: "destructive" });

  const requestCard = useMutation({ mutationFn: () => requestWalletCard(walletId!), onSuccess: refresh, onError: fail });
  const freeze = useMutation({ mutationFn: () => freezeCard(card!.id), onSuccess: (c) => { refresh(c); toast({ title: "Card frozen", description: "No new payments will go through." }); }, onError: fail });
  const removeToken = useMutation({ mutationFn: (tokenId: string) => removeCardFromWallet(card!.id, tokenId), onSuccess: () => refresh(), onError: fail });

  const onPin = async (pin: string) => {
    if (!card || !pinAction) return;
    if (pinAction.kind === "reveal") {
      const r = await revealCard(card.id, pin);
      if (r.kind === "hosted" && r.url) await Linking.openURL(r.url);
      else setRevealed(r);
    } else if (pinAction.kind === "unfreeze") {
      refresh(await unfreezeCard(card.id, pin));
      toast({ title: "Card active", description: "Payments are allowed again." });
    } else if (pinAction.kind === "replace") {
      refresh(await replaceCard(card.id, pin));
      toast({ title: "New card issued", description: "Your old card number no longer works." });
    } else if (pinAction.kind === "controls") {
      refresh(await updateCardControls(card.id, pin, pinAction.changes));
    } else if (pinAction.kind === "wallet") {
      setPinAction(null);
      try {
        const r = await addToPhoneWallet(card, pin);
        refresh();
        if (r === "added") toast({ title: `Added to ${WALLET_NAME[phoneWallet]}`, description: "Visa is confirming it, usually in under a minute. Then just tap your phone to pay." });
      } catch (e: any) { toast({ title: "Couldn't add the card", description: e?.message, variant: "destructive" }); }
      return;
    }
    setPinAction(null);
  };

  const currency = wallet?.currency || card?.billingCurrency || "ZAR";
  const header = (
    <View style={styles.header}>
      <TouchableOpacity onPress={() => router.back()} style={styles.backButton}>
        <Ionicons name="arrow-back" size={24} color={colors.text} />
      </TouchableOpacity>
      <Text style={[styles.headerTitle, { color: colors.text }]}>{wallet?.title || "Card"}</Text>
      <View style={{ width: 40 }} />
    </View>
  );

  if (!wallets) {
    return <View style={[styles.container, { backgroundColor: colors.background }]}>{header}<ActivityIndicator color={colors.primary} /></View>;
  }

  // Wallets loaded but none matches the link (no walletId, or not theirs): say so instead of spinning forever.
  if (!wallet) {
    return (
      <View style={[styles.container, { backgroundColor: colors.background }]}>
        {header}
        <View style={{ alignItems: "center", padding: 32, gap: 12 }}>
          <Ionicons name="card-outline" size={40} color={colors.textMuted} />
          <Text style={{ color: colors.text, fontSize: 17, fontWeight: "700", textAlign: "center" }}>
            Card not found
          </Text>
          <Text style={{ color: colors.textMuted, textAlign: "center" }}>
            Open a wallet from the Cards tab to see its card.
          </Text>
          <TouchableOpacity onPress={() => router.replace("/(tabs)/wallet" as any)} accessibilityRole="button"
            style={{ marginTop: 8, backgroundColor: colors.primary, borderRadius: 12, paddingVertical: 12, paddingHorizontal: 20 }}>
            <Text style={{ color: "#FFFFFF", fontWeight: "600" }}>Go to Cards</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }


  if (!issuedId) {
    return (
      <View style={[styles.container, { backgroundColor: colors.background, padding: 24 }]}>
        {header}
        <View style={[styles.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Ionicons name="card-outline" size={36} color={colors.primary} />
          <Text style={[styles.panelTitle, { color: colors.text }]}>Your Visa card is on its way</Text>
          <Text style={[styles.muted, { color: colors.textMuted }]}>
            Every BukkaPay wallet gets a Visa card for online payments and tap to pay. If it hasn't appeared yet, request it now.
          </Text>
          <TouchableOpacity style={[styles.primaryBtn, { backgroundColor: colors.primary }]} onPress={() => requestCard.mutate()} disabled={requestCard.isPending}>
            <Text style={styles.primaryBtnText}>{requestCard.isPending ? "Requesting…" : "Get my card"}</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  if (isLoading || !card) {
    return <View style={[styles.container, { backgroundColor: colors.background }]}>{header}<ActivityIndicator color={colors.primary} /></View>;
  }

  const expiry = card.expMonth ? `${String(card.expMonth).padStart(2, "0")}/${String(card.expYear).slice(-2)}` : "—";
  const frozen = card.status === "frozen";
  const phoneToken = activeToken(card);
  const settingUp = pendingToken(card);
  const toggle = (key: keyof CardControls, value: boolean) => setPinAction({ kind: "controls", changes: { [key]: value } });

  return (
    <ScrollView style={[styles.container, { backgroundColor: colors.background }]} contentContainerStyle={styles.content}>
      {header}

      <WalletCard
        title={wallet.title || `${currency} wallet`}
        cardStatus={card.status}
        cardNumber={revealed?.pan ? revealed.pan.replace(/(.{4})/g, "$1 ").trim() : `•••• •••• •••• ${card.last4 || "••••"}`}
        holderName={card.cardholderName}
        expiryDate={expiry}
        balance={Number(wallet.balance)}
        currency={getCurrency(currency).symbol}
      />

      {frozen && card.frozenReason === "no_funds" && (
        <View style={[styles.notice, { backgroundColor: "#FEF3C7" }]}>
          <Ionicons name="wallet-outline" size={18} color="#B45309" />
          <Text style={[styles.noticeText, { color: "#78350F" }]}>Paused because this wallet is empty, so no payment can fail or cost you. Top up and it switches back on by itself.</Text>
          <TouchableOpacity accessibilityRole="button" onPress={() => router.push("/(screens)/topup" as any)}>
            <Text style={{ color: "#B45309", fontWeight: "700" }}>Top up</Text>
          </TouchableOpacity>
        </View>
      )}
      {card.status === "pending_kyc" && (
        <View style={[styles.notice, { backgroundColor: colors.primaryLight }]}>
          <Ionicons name="shield-checkmark-outline" size={18} color={colors.primary} />
          <Text style={[styles.noticeText, { color: colors.text }]}>Verify your identity to activate this card. It's issued as soon as your ID is approved.</Text>
          <TouchableOpacity accessibilityRole="button" accessibilityLabel="Verify your identity"
            onPress={() => router.push({ pathname: "/(auth)/kyc-verification", params: { returnTo: `/card?walletId=${walletId}` } } as any)}>
            <Text style={{ color: colors.primary, fontWeight: "700" }}>Verify</Text>
          </TouchableOpacity>
        </View>
      )}
      {Number(card.overdraftOutstanding) > 0 && (
        <View style={[styles.notice, { backgroundColor: "#FEF2F2" }]}>
          <Ionicons name="alert-circle-outline" size={18} color="#DC2626" />
          <Text style={[styles.noticeText, { color: "#7F1D1D" }]}>
            A card payment cleared for more than your balance. Top up {getCurrency(currency).symbol}{card.overdraftOutstanding} and your card resumes automatically.
          </Text>
        </View>
      )}

      {revealed && (
        <View style={[styles.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={styles.row}>
            <Text style={[styles.label, { color: colors.textMuted }]}>Card number</Text>
            <TouchableOpacity onPress={async () => { await Clipboard.setStringAsync(revealed.pan || ""); toast({ title: "Copied" }); }}>
              <Ionicons name="copy-outline" size={18} color={colors.primary} />
            </TouchableOpacity>
          </View>
          <Text style={[styles.mono, { color: colors.text }]}>{revealed.pan}</Text>
          <View style={[styles.row, { marginTop: 12 }]}>
            <View><Text style={[styles.label, { color: colors.textMuted }]}>Expiry</Text><Text style={[styles.value, { color: colors.text }]}>{expiry}</Text></View>
            <View><Text style={[styles.label, { color: colors.textMuted }]}>CVV</Text><Text style={[styles.value, { color: colors.text }]}>{revealed.cvv}</Text></View>
          </View>
          {revealed.kind === "sandbox" && <Text style={[styles.muted, { color: colors.textMuted, marginTop: 8 }]}>Test card (sandbox) — works only in the BukkaPay test environment.</Text>}
          <Text style={[styles.muted, { color: colors.textMuted, marginTop: 4 }]}>Details hide automatically in a minute.</Text>
        </View>
      )}

      {(card.status === "active" || frozen) && (
        <View style={styles.actions}>
          <Action icon="eye-outline" label="Details" onPress={() => setPinAction({ kind: "reveal" })} disabled={frozen} colors={colors} />
          {frozen && card.frozenReason === "no_funds" ? (
            <Action icon="add-circle-outline" label="Top up" onPress={() => router.push("/(screens)/topup" as any)} colors={colors} />
          ) : (
            <Action icon={frozen ? "play-outline" : "snow-outline"} label={frozen ? "Unfreeze" : "Freeze"}
              onPress={() => (frozen ? setPinAction({ kind: "unfreeze" }) : freeze.mutate())} colors={colors} />
          )}
          <Action icon="refresh-outline" label="Replace" onPress={() => setPinAction({ kind: "replace" })} colors={colors} />
        </View>
      )}

      {(card.status === "active" || frozen) && (
        <View style={[styles.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[styles.panelTitle, { color: colors.text }]}>Where this card works</Text>
          {([
            ["online", "globe-outline", "Online payments", "Shops, apps and subscriptions"],
            ["contactless", "wifi", "Tap to pay", "Card machines, with your phone or card"],
          ] as [keyof CardControls, any, string, string][]).map(([key, icon, label, hint]) => (
            <View key={key} style={styles.quickRow}>
              <View style={[styles.quickIcon, { backgroundColor: card.controls[key] ? colors.primaryLight : colors.border }]}>
                <Ionicons name={icon} size={18} color={card.controls[key] ? colors.primary : colors.textMuted}
                  style={key === "contactless" ? { transform: [{ rotate: "90deg" }] } : undefined} />
              </View>
              <View style={{ flex: 1 }}>
                <Text style={[styles.value, { color: colors.text }]}>{label}</Text>
                <Text style={[styles.muted, { color: colors.textMuted }]}>{card.controls[key] ? hint : "Off: these payments are declined"}</Text>
              </View>
              <Switch value={Boolean(card.controls[key])} onValueChange={(v) => toggle(key, v)} trackColor={{ true: colors.primary }}
                accessibilityLabel={`${label} ${card.controls[key] ? "on" : "off"}`} />
            </View>
          ))}
          <Text style={[styles.muted, { color: colors.textMuted }]}>Switching asks for your PIN and takes effect immediately.</Text>
        </View>
      )}

      {card.status === "active" && (
        <View style={[styles.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={styles.row}>
            <Text style={[styles.panelTitle, { color: colors.text }]}>Tap to pay</Text>
            <Ionicons name="wifi" size={20} color={colors.primary} style={{ transform: [{ rotate: "90deg" }] }} />
          </View>
          {card.form === "physical" && (
            <Text style={[styles.muted, { color: colors.textMuted }]}>
              {card.controls.contactless ? "Your physical card taps at any contactless card machine." : "Contactless is off for your physical card. Switch it on in Card controls."}
            </Text>
          )}
          {!card.controls.contactless ? (
            <View style={[styles.notice, { backgroundColor: "#FEF3C7" }]}>
              <Ionicons name="pause-circle-outline" size={18} color="#B45309" />
              <Text style={[styles.noticeText, { color: "#78350F" }]}>Tap to pay is switched off for this card. Turn it on above to pay at card machines.</Text>
            </View>
          ) : phoneToken ? (
            <>
              <View style={[styles.notice, { backgroundColor: "#ECFDF5" }]}>
                <Ionicons name="checkmark-circle" size={18} color="#059669" />
                <Text style={[styles.noticeText, { color: "#065F46" }]}>In {WALLET_NAME[phoneToken.wallet]}{phoneToken.tokenLast4 ? ` · device card •••• ${phoneToken.tokenLast4}` : ""}. Ready to tap anywhere Visa is accepted.</Text>
              </View>
              <TouchableOpacity style={[styles.primaryBtn, { backgroundColor: "#010C38" }]} onPress={() => setTapOpen(true)}>
                <Ionicons name="phone-portrait-outline" size={16} color="#fff" />
                <Text style={styles.primaryBtnText}>Pay with your phone</Text>
              </TouchableOpacity>
              <TouchableOpacity onPress={() => removeToken.mutate(phoneToken.id)}><Text style={{ color: "#DC2626", fontWeight: "600", textAlign: "center" }}>Remove from {WALLET_NAME[phoneToken.wallet]}</Text></TouchableOpacity>
            </>
          ) : settingUp ? (
            <View style={[styles.notice, { backgroundColor: colors.primaryLight }]}>
              <ActivityIndicator color={colors.primary} />
              <Text style={[styles.noticeText, { color: colors.text }]}>Visa is confirming your card in {WALLET_NAME[settingUp.wallet]}. This usually takes under a minute.</Text>
            </View>
          ) : support?.ok ? (
            <>
              <Text style={[styles.muted, { color: colors.textMuted }]}>Add this card to {WALLET_NAME[phoneWallet]} and pay by holding your phone to any contactless card machine, anywhere in the world. Payments come straight from your {currency} balance.</Text>
              <TouchableOpacity style={[styles.primaryBtn, { backgroundColor: "#000" }]} onPress={() => setPinAction({ kind: "wallet", wallet: phoneWallet })}>
                <Ionicons name={Platform.OS === "ios" ? "logo-apple" : "logo-google"} size={16} color="#fff" />
                <Text style={styles.primaryBtnText}>Add to {WALLET_NAME[phoneWallet]}</Text>
              </TouchableOpacity>
            </>
          ) : support ? (
            <View style={[styles.notice, { backgroundColor: colors.primaryLight }]}>
              <Ionicons name="information-circle-outline" size={18} color={colors.primary} />
              <Text style={[styles.noticeText, { color: colors.text }]}>{support.message}</Text>
            </View>
          ) : <ActivityIndicator color={colors.primary} />}
        </View>
      )}

      {(card.status === "active" || frozen) && (
        <View style={[styles.panel, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[styles.panelTitle, { color: colors.text }]}>More controls</Text>
          {([
            ["chip", "Chip & PIN"], ["international", "Payments abroad"], ["atm", "ATM withdrawals"],
          ] as [keyof CardControls, string][]).map(([key, label]) => (
            <View key={key} style={styles.row}>
              <Text style={[styles.value, { color: colors.text }]}>{label}</Text>
              <Switch value={Boolean(card.controls[key])} onValueChange={(v) => toggle(key, v)} trackColor={{ true: colors.primary }} />
            </View>
          ))}
          <Text style={[styles.muted, { color: colors.textMuted }]}>Changes ask for your PIN.</Text>
        </View>
      )}

      <Text style={[styles.sectionTitle, { color: colors.text }]}>Card activity</Text>
      {(activity || []).length === 0 && <Text style={[styles.muted, { color: colors.textMuted }]}>No card payments yet.</Text>}
      {(activity || []).map((a) => (
        <View key={a.id} style={[styles.activityRow, { borderColor: colors.border }]}>
          <View style={{ flex: 1 }}>
            <Text style={[styles.value, { color: colors.text }]}>{a.merchantName || "Card payment"}</Text>
            <Text style={[styles.muted, { color: colors.textMuted }]}>
              {new Date(a.createdAt).toLocaleString()} · {a.status === "declined" ? DECLINE_TEXT[a.declineReason || ""] || "Declined" : a.status === "approved" ? "Pending" : a.status}
              {a.merchantCurrency && a.merchantCurrency !== a.currency ? ` · ${a.merchantCurrency} ${a.merchantAmount}` : ""}
            </Text>
          </View>
          <Text style={[styles.value, { color: a.status === "declined" || a.status === "reversed" || a.status === "expired" ? colors.textMuted : colors.text }]}>
            -{getCurrency(a.currency).symbol}{(Number(a.amount) + Number(a.fee)).toFixed(2)}
          </Text>
        </View>
      ))}

      <Modal visible={tapOpen} animationType="slide" onRequestClose={() => setTapOpen(false)}>
        <View style={styles.tapScreen}>
          <TouchableOpacity onPress={() => setTapOpen(false)} style={styles.tapClose} accessibilityLabel="Close"><Ionicons name="close" size={28} color="#fff" /></TouchableOpacity>
          <View style={styles.tapRing}><View style={styles.tapRingInner}><Ionicons name="wifi" size={64} color="#fff" style={{ transform: [{ rotate: "90deg" }] }} /></View></View>
          <Text style={styles.tapTitle}>Hold near the card machine</Text>
          <Text style={styles.tapSub}>{wallet?.title || "Your card"} · Visa •••• {phoneToken?.tokenLast4 || card.last4}</Text>
          <View style={{ gap: 12, marginTop: 28, alignSelf: "stretch" }}>
            {TAP_STEPS[Platform.OS === "ios" ? "ios" : "android"].map((t, i) => (
              <View key={t} style={styles.tapStep}><Text style={styles.tapStepNo}>{i + 1}</Text><Text style={styles.tapStepText}>{t}</Text></View>
            ))}
          </View>
          <TouchableOpacity style={styles.tapWalletBtn} onPress={openPhoneWallet}>
            <Text style={styles.tapWalletText}>Open {WALLET_NAME[phoneWallet]}</Text>
          </TouchableOpacity>
          <Text style={styles.tapFoot}>Paid from your {currency} balance. Approved payments appear in Card activity.</Text>
        </View>
      </Modal>

      <PinPrompt
        visible={pinAction !== null}
        title="Confirm PIN"
        subtitle={pinAction?.kind === "reveal" ? "Enter your PIN to see your card details." : "Enter your PIN to continue."}
        onCancel={() => setPinAction(null)}
        onSubmit={onPin}
      />
    </ScrollView>
  );
}

function Action({ icon, label, onPress, disabled, colors }: { icon: any; label: string; onPress: () => void; disabled?: boolean; colors: any }) {
  return (
    <TouchableOpacity style={[styles.action, { opacity: disabled ? 0.4 : 1 }]} onPress={onPress} disabled={disabled}>
      <View style={[styles.actionIcon, { backgroundColor: colors.primaryLight }]}><Ionicons name={icon} size={20} color={colors.primary} /></View>
      <Text style={[styles.actionLabel, { color: colors.text }]}>{label}</Text>
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  content: { paddingHorizontal: 20, paddingBottom: 80, gap: 16 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: Platform.OS === "ios" ? 56 : 44, paddingBottom: 8 },
  backButton: { width: 40, height: 40, justifyContent: "center" },
  headerTitle: { fontSize: 18, fontWeight: "700" },
  panel: { borderRadius: 16, borderWidth: 1, padding: 16, gap: 10 },
  panelTitle: { fontSize: 16, fontWeight: "700" },
  muted: { fontSize: 13, lineHeight: 18 },
  primaryBtn: { flexDirection: "row", gap: 8, borderRadius: 12, paddingVertical: 12, alignItems: "center", justifyContent: "center", marginTop: 4 },
  primaryBtnText: { color: "#fff", fontWeight: "700", fontSize: 15 },
  notice: { flexDirection: "row", alignItems: "center", gap: 10, borderRadius: 12, padding: 12 },
  noticeText: { flex: 1, fontSize: 13, lineHeight: 18 },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  label: { fontSize: 11, textTransform: "uppercase", letterSpacing: 0.5 },
  value: { fontSize: 15, fontWeight: "600" },
  mono: { fontFamily: Platform.OS === "ios" ? "Menlo" : "monospace", fontSize: 18, letterSpacing: 1.5, fontWeight: "600" },
  actions: { flexDirection: "row", justifyContent: "space-around" },
  action: { alignItems: "center", gap: 6 },
  actionIcon: { width: 48, height: 48, borderRadius: 14, alignItems: "center", justifyContent: "center" },
  actionLabel: { fontSize: 12, fontWeight: "600" },
  sectionTitle: { fontSize: 16, fontWeight: "700", marginTop: 8 },
  tapScreen: { flex: 1, backgroundColor: "#010C38", alignItems: "center", justifyContent: "center", padding: 28 },
  tapClose: { position: "absolute", top: Platform.OS === "ios" ? 60 : 32, right: 20, padding: 8 },
  tapRing: { width: 200, height: 200, borderRadius: 100, backgroundColor: "rgba(0,82,255,0.18)", alignItems: "center", justifyContent: "center" },
  tapRingInner: { width: 140, height: 140, borderRadius: 70, backgroundColor: "rgba(0,82,255,0.45)", alignItems: "center", justifyContent: "center" },
  tapTitle: { color: "#fff", fontSize: 24, fontWeight: "800", marginTop: 32, textAlign: "center" },
  tapSub: { color: "rgba(255,255,255,0.65)", fontSize: 14, marginTop: 6 },
  tapStep: { flexDirection: "row", alignItems: "center", gap: 12, backgroundColor: "rgba(255,255,255,0.06)", borderRadius: 14, padding: 14 },
  tapStepNo: { color: "#22D3EE", fontWeight: "800", fontSize: 16, width: 20 },
  tapStepText: { color: "#fff", fontSize: 15, flex: 1 },
  tapWalletBtn: { marginTop: 24, backgroundColor: "#fff", borderRadius: 14, paddingVertical: 14, paddingHorizontal: 28 },
  tapWalletText: { color: "#010C38", fontWeight: "800", fontSize: 15 },
  tapFoot: { color: "rgba(255,255,255,0.45)", fontSize: 12, marginTop: 20, textAlign: "center" },
  quickRow: { flexDirection: "row", alignItems: "center", gap: 12, paddingVertical: 4 },
  quickIcon: { width: 38, height: 38, borderRadius: 12, alignItems: "center", justifyContent: "center" },
  activityRow: { flexDirection: "row", alignItems: "center", paddingVertical: 10, borderBottomWidth: StyleSheet.hairlineWidth, gap: 12 },
});
