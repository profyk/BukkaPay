/**
 * Transaction rows for Home (recent activity) and the Activity screen. Each row opens its slip. Money in / out comes
 * from the API's `direction` (credit = in); amounts carry the wallet's currency symbol.
 */
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { View, Text, StyleSheet, TouchableOpacity } from "react-native";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";

const iconMap: Record<string, keyof typeof Ionicons.glyphMap> = {
  "arrow-up-right": "arrow-up-outline",
  "arrow-down-left": "arrow-down-outline",
  "shopping-cart": "cart-outline",
  "credit-card": "card-outline",
  phone: "call-outline",
  wifi: "wifi-outline",
  zap: "flash-outline",
  coffee: "cafe-outline",
  home: "home-outline",
  car: "car-outline",
  gift: "gift-outline",
  send: "send-outline",
  download: "download-outline",
  link: "link-outline",
  "refresh-cw": "refresh-outline",
  refresh: "refresh-outline",
  plane: "airplane-outline",
  store: "storefront-outline",
};

export const isIncoming = (tx: any) => tx.direction ? tx.direction === "in" : (tx.type === "credit" || tx.type === "income");

function iconFor(tx: any, incoming: boolean): keyof typeof Ionicons.glyphMap {
  const key = tx.icon ?? tx.iconName;
  if (typeof key === "string" && iconMap[key]) return iconMap[key];
  return incoming ? "arrow-down-outline" : "arrow-up-outline";
}

function when(iso?: string, fallback?: string) {
  if (!iso) return fallback ?? "";
  return new Date(iso).toLocaleString("en-ZA", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function ActivityRow({ tx, onPress }: { tx: any; onPress?: () => void }) {
  const { colors, darkMode } = useTheme();
  const router = useRouter();
  const incoming = isIncoming(tx);
  const sym = tx.currency ? getCurrency(tx.currency).symbol : "";
  const amount = Number(tx.amount);
  const open = onPress ?? (() => router.push({ pathname: "/(screens)/transaction-slip", params: { id: tx.id } } as any));
  return (
    <TouchableOpacity onPress={open} accessibilityRole="button"
      accessibilityLabel={`${tx.title}, ${incoming ? "received" : "paid"} ${sym}${amount.toFixed(2)}`} style={styles.transactionRow}>
      <View style={styles.leftSection}>
        <View style={[styles.iconCircle, {
          backgroundColor: incoming ? (darkMode ? "rgba(16,185,129,0.15)" : "rgba(16,185,129,0.1)") : colors.surface }]}>
          <Ionicons name={iconFor(tx, incoming)} size={20} color={incoming ? colors.success : colors.textSecondary} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[styles.txTitle, { color: colors.text }]} numberOfLines={1}>{tx.title}</Text>
          <Text style={[styles.txMeta, { color: colors.textMuted }]} numberOfLines={1}>
            {when(tx.createdAt, tx.date)}{tx.category ? ` • ${tx.category}` : ""}
          </Text>
        </View>
      </View>
      <Text style={[styles.txAmount, { color: incoming ? colors.success : colors.text }]}>
        {incoming ? "+" : "−"}{sym}{amount.toLocaleString("en-ZA", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
      </Text>
    </TouchableOpacity>
  );
}

export default function TransactionList({ transactions }: { transactions: any[] }) {
  return (
    <View style={styles.container}>
      {transactions.map((tx) => <ActivityRow key={tx.id} tx={tx} />)}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { gap: 4 },
  transactionRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 10, gap: 12 },
  leftSection: { flexDirection: "row", alignItems: "center", gap: 12, flex: 1 },
  iconCircle: { width: 44, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center" },
  txTitle: { fontSize: 15, fontWeight: "600" },
  txMeta: { fontSize: 12, marginTop: 2 },
  txAmount: { fontSize: 15, fontWeight: "700" },
});
