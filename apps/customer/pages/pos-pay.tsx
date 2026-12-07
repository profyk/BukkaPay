/**
 * Scan & Pay at a retail checkout (BukkaPay POS Connect — merchant-presented dynamic QR only).
 * The till shows a one-time code; this screen asks the server what it is (merchant, store, till, amount — never
 * trusted from the code), shows what each wallet would be debited (exchange rate and any fee shown before paying),
 * and pays only after the PIN / Face ID / fingerprint. Success is shown only when the server confirms it.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import { ActivityIndicator, ScrollView, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQueryClient } from "@tanstack/react-query";
import PinPrompt from "../components/PinPrompt";
import { API_BASE } from "../lib/config";
import { getAuthHeader } from "../lib/auth";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";

type Option = { cardId: string; walletCurrency: string; title: string; customerFee: string; checkoutTotal: string
  rate: string | null; spreadPct: string | null; debitAmount: string | null; available?: string; eligible: boolean; reason: string | null }
type Checkout = { transactionId: string; merchantName: string; storeName: string | null; storeCity: string | null
  till: string | null; description: string | null; amount: string; currency: string; expiresAt: string
  sandbox: boolean; options: Option[] }
type Result = { status: string; amount: string; currency: string; debitAmount: string | null; debitCurrency: string | null
  fxRate: string | null; merchantName: string | null; storeName: string | null; transactionId: string }

const money = (ccy: string, v: string | number | null | undefined) =>
  `${getCurrency(ccy as any).symbol}${Number(v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

async function call(path: string, body: unknown) {
  const res = await fetch(API_BASE + path, { method: "POST", headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
    body: JSON.stringify(body) })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw Object.assign(new Error(data.error || "Something went wrong"), { status: res.status })
  return data
}

export default function PosPay() {
  const { payload } = useLocalSearchParams<{ payload?: string }>()
  const router = useRouter()
  const queryClient = useQueryClient()
  const { colors } = useTheme()
  const [checkout, setCheckout] = useState<Checkout | null>(null)
  const [error, setError] = useState<{ title: string; message: string } | null>(null)
  const [cardId, setCardId] = useState<string | null>(null)
  const [pinOpen, setPinOpen] = useState(false)
  const [result, setResult] = useState<Result | null>(null)
  const [now, setNow] = useState(Date.now())
  const loaded = useRef(false)

  useEffect(() => {
    if (loaded.current || !payload) return
    loaded.current = true // one scan → one lookup (a duplicate scan can't start a second payment)
    call("/api/pos/scan", { payload: String(payload) })
      .then((c: Checkout) => {
        setCheckout(c)
        setCardId((c.options.find((o) => o.eligible && o.walletCurrency === c.currency) ?? c.options.find((o) => o.eligible))?.cardId ?? null)
      })
      .catch((e) => setError({
        title: e.status === 409 ? "Can't pay this code" : e.status === 400 || e.status === 404 ? "Not a valid checkout code" : "Couldn't load the checkout",
        message: e.message === "Failed to fetch" ? "Check your connection and scan again." : e.message }))
  }, [payload])

  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])
  const secondsLeft = checkout ? Math.max(0, Math.floor((new Date(checkout.expiresAt).getTime() - now) / 1000)) : 0
  const option = useMemo(() => checkout?.options.find((o) => o.cardId === cardId) ?? null, [checkout, cardId])

  const pay = async (pin: string) => {
    if (!checkout || !option) return
    const r = await call("/api/pos/pay", { transactionId: checkout.transactionId, cardId: option.cardId, pin,
                                           expectedDebit: option.debitAmount })
    setPinOpen(false)
    setResult(r)
    queryClient.invalidateQueries({ queryKey: ["cards"] })
    queryClient.invalidateQueries({ queryKey: ["transactions"] })
  }

  const card = { backgroundColor: colors.card, borderColor: colors.border }
  if (error) {
    return (
      <View style={[styles.center, { backgroundColor: colors.background }]}>
        <Ionicons name="alert-circle" size={56} color="#DC2626" />
        <Text style={[styles.h1, { color: colors.text }]}>{error.title}</Text>
        <Text style={[styles.muted, { color: colors.textMuted }]}>{error.message}</Text>
        <TouchableOpacity style={styles.primary} onPress={() => router.back()}><Text style={styles.primaryText}>Back to scanner</Text></TouchableOpacity>
      </View>
    )
  }
  if (result) {
    const ok = result.status === "successful"
    return (
      <View style={[styles.center, { backgroundColor: colors.background }]}>
        <Ionicons name={ok ? "checkmark-circle" : "time"} size={64} color={ok ? "#16A34A" : "#D97706"} />
        <Text style={[styles.h1, { color: colors.text }]}>{ok ? "Payment successful" : "Payment processing"}</Text>
        <Text style={[styles.big, { color: colors.text }]}>{money(result.currency, result.amount)}</Text>
        <Text style={[styles.muted, { color: colors.textMuted }]}>to {result.merchantName}{result.storeName ? ` · ${result.storeName}` : ""}</Text>
        {result.debitCurrency && result.debitCurrency !== result.currency && (
          <Text style={[styles.muted, { color: colors.textMuted }]}>{money(result.debitCurrency, result.debitAmount)} taken from your wallet</Text>
        )}
        <Text style={[styles.ref, { color: colors.textMuted }]}>Ref {result.transactionId}</Text>
        {ok && <Text style={[styles.muted, { color: colors.textMuted }]}>The till has been told. Show this screen if the cashier asks.</Text>}
        <TouchableOpacity style={styles.primary} onPress={() => router.replace("/(tabs)" as any)}><Text style={styles.primaryText}>Done</Text></TouchableOpacity>
      </View>
    )
  }
  if (!checkout) {
    return <View style={[styles.center, { backgroundColor: colors.background }]}><ActivityIndicator size="large" color={colors.primary} /></View>
  }
  const expired = secondsLeft <= 0
  return (
    <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={styles.page}>
      {checkout.sandbox && <Text style={styles.sandbox}>SANDBOX — no real money</Text>}
      <View style={[styles.card, card]}>
        <Text style={[styles.label, { color: colors.textMuted }]}>Pay</Text>
        <Text style={[styles.h1, { color: colors.text }]}>{checkout.merchantName}</Text>
        <Text style={[styles.muted, { color: colors.textMuted }]}>
          {[checkout.storeName, checkout.storeCity, checkout.till ? `Till ${checkout.till}` : null].filter(Boolean).join(" · ")}
        </Text>
        <Text style={[styles.big, { color: colors.text }]}>{money(checkout.currency, checkout.amount)}</Text>
        {checkout.description && <Text style={[styles.muted, { color: colors.textMuted }]}>{checkout.description}</Text>}
        <Text style={[styles.expiry, { color: expired ? "#DC2626" : colors.textMuted }]}>
          {expired ? "This code has expired — ask the cashier for a new one" : `Code valid for ${Math.floor(secondsLeft / 60)}:${String(secondsLeft % 60).padStart(2, "0")}`}
        </Text>
      </View>

      <Text style={[styles.section, { color: colors.text }]}>Pay from</Text>
      {checkout.options.map((o) => {
        const on = o.cardId === cardId
        return (
          <TouchableOpacity key={o.cardId} disabled={!o.eligible} onPress={() => setCardId(o.cardId)} accessibilityRole="radio"
            accessibilityState={{ selected: on, disabled: !o.eligible }}
            style={[styles.option, card, on && { borderColor: colors.primary, borderWidth: 2 }, !o.eligible && { opacity: 0.5 }]}>
            <Ionicons name={on ? "radio-button-on" : "radio-button-off"} size={20} color={on ? colors.primary : colors.textMuted} />
            <View style={{ flex: 1 }}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>{o.walletCurrency} wallet</Text>
              <Text style={{ color: colors.textMuted, fontSize: 12 }}>
                {o.available != null ? `Available ${money(o.walletCurrency, o.available)}` : o.reason}
              </Text>
              {o.eligible && o.rate && (
                <Text style={{ color: colors.textMuted, fontSize: 12 }}>1 {o.walletCurrency} = {Number(o.rate).toFixed(4)} {checkout.currency}{o.spreadPct ? ` · ${o.spreadPct}% conversion margin` : ""}</Text>
              )}
              {!o.eligible && o.reason && <Text style={{ color: "#DC2626", fontSize: 12 }}>{o.reason}</Text>}
            </View>
            {o.debitAmount && <Text style={{ color: colors.text, fontWeight: "800" }}>{money(o.walletCurrency, o.debitAmount)}</Text>}
          </TouchableOpacity>
        )
      })}

      {option && (
        <View style={[styles.card, card]}>
          <Row label="Checkout amount" value={money(checkout.currency, checkout.amount)} colors={colors} />
          {Number(option.customerFee) > 0 && <Row label="BukkaPay fee" value={money(checkout.currency, option.customerFee)} colors={colors} />}
          {option.rate && <Row label="Exchange rate" value={`1 ${option.walletCurrency} = ${Number(option.rate).toFixed(4)} ${checkout.currency}`} colors={colors} />}
          {option.rate && option.spreadPct && <Row label="Conversion margin" value={`${option.spreadPct}% (included)`} colors={colors} />}
          <Row label="Taken from your wallet" value={money(option.walletCurrency, option.debitAmount)} colors={colors} strong />
        </View>
      )}

      <TouchableOpacity style={[styles.primary, (!option?.eligible || expired) && { opacity: 0.5 }]} disabled={!option?.eligible || expired}
        onPress={() => setPinOpen(true)} accessibilityRole="button">
        <Text style={styles.primaryText}>{option ? `Pay ${money(option.walletCurrency, option.debitAmount)}` : "Choose a wallet"}</Text>
      </TouchableOpacity>
      <TouchableOpacity onPress={() => router.back()} style={{ alignSelf: "center", padding: 12 }}>
        <Text style={{ color: colors.textMuted, fontWeight: "600" }}>Cancel</Text>
      </TouchableOpacity>
      <PinPrompt visible={pinOpen} title="Confirm payment" subtitle={option ? `${money(option.walletCurrency, option.debitAmount)} to ${checkout.merchantName}` : undefined}
        onCancel={() => setPinOpen(false)} onSubmit={pay} />
    </ScrollView>
  )
}

function Row({ label, value, colors, strong }: { label: string; value: string; colors: any; strong?: boolean }) {
  return (
    <View style={styles.row}>
      <Text style={{ color: colors.textMuted }}>{label}</Text>
      <Text style={{ color: colors.text, fontWeight: strong ? "800" : "600" }}>{value}</Text>
    </View>
  )
}

const styles = StyleSheet.create({
  page: { padding: 16, gap: 12, paddingBottom: 40 },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 24, gap: 10 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 4 },
  label: { fontSize: 12, fontWeight: "700", letterSpacing: 1, textTransform: "uppercase" },
  h1: { fontSize: 22, fontWeight: "800", textAlign: "center" },
  big: { fontSize: 34, fontWeight: "800", marginVertical: 6, textAlign: "center" },
  muted: { fontSize: 14, textAlign: "center" },
  ref: { fontSize: 12, fontFamily: "monospace" },
  expiry: { fontSize: 12, marginTop: 6, textAlign: "center", fontWeight: "600" },
  section: { fontSize: 15, fontWeight: "800", marginTop: 4 },
  option: { flexDirection: "row", alignItems: "center", gap: 12, borderWidth: 1, borderRadius: 14, padding: 14 },
  row: { flexDirection: "row", justifyContent: "space-between", paddingVertical: 4 },
  primary: { backgroundColor: "#7C3AED", borderRadius: 14, paddingVertical: 16, alignItems: "center", marginTop: 8, alignSelf: "stretch" },
  primaryText: { color: "#FFFFFF", fontSize: 17, fontWeight: "700" },
  sandbox: { backgroundColor: "#FEF3C7", color: "#92400E", textAlign: "center", fontWeight: "800", padding: 6, borderRadius: 8 },
})
