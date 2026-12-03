/** BukkaPay Digital Marketplace — home, categories and search. Availability is decided by the server. */
import { useState } from "react";
import { ActivityIndicator, Image, RefreshControl, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { marketHome, money, searchProducts, type ApiError, type ProductCard } from "../lib/commerce";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";

export function ProductTile({ p, wide }: { p: ProductCard; wide?: boolean }) {
  const router = useRouter();
  const { colors } = useTheme();
  return (
    <TouchableOpacity onPress={() => router.push({ pathname: "/(screens)/marketplace-product", params: { id: p.id } } as any)}
      accessibilityRole="button" accessibilityLabel={`${p.name} by ${p.seller.name}`}
      style={[styles.tile, wide ? styles.tileWide : styles.tileNarrow, { backgroundColor: colors.card, borderColor: colors.border }]}>
      <View style={[styles.logo, { backgroundColor: colors.surface }]}>
        {p.logoUrl ? <Image source={{ uri: p.logoUrl }} style={styles.logoImg} /> : <Ionicons name="cube-outline" size={26} color={PRIMARY} />}
      </View>
      <View style={{ flex: wide ? 1 : undefined }}>
        <Text style={[styles.tileName, { color: colors.text }]} numberOfLines={1}>{p.name}</Text>
        <Text style={[styles.tileSeller, { color: colors.textMuted }]} numberOfLines={1}>{p.seller.name}</Text>
        <View style={styles.tileMeta}>
          {p.fromPrice && (
            <Text style={[styles.price, { color: colors.text }]}>
              {p.type === "subscription" ? "from " : ""}{money(p.fromPrice, p.currency)}{p.fromInterval && p.fromInterval !== "one_time" ? `/${p.fromInterval}` : ""}
            </Text>
          )}
          {p.rating != null && <Text style={[styles.rating, { color: colors.textMuted }]}>★ {p.rating} ({p.reviews})</Text>}
        </View>
      </View>
    </TouchableOpacity>
  );
}

function Row({ title, items }: { title: string; items: ProductCard[] }) {
  const { colors } = useTheme();
  if (!items.length) return null;
  return (
    <View style={{ marginTop: 22 }}>
      <Text style={[styles.section, { color: colors.text }]}>{title}</Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 12, paddingRight: 16 }}>
        {items.map((p) => <ProductTile key={p.id} p={p} />)}
      </ScrollView>
    </View>
  );
}

export function Unavailable({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  const { colors } = useTheme();
  const router = useRouter();
  const soon = error.status === 503;
  return (
    <View style={styles.empty}>
      <Ionicons name={soon ? "time-outline" : "lock-closed-outline"} size={40} color={colors.textMuted} />
      <Text style={[styles.emptyTitle, { color: colors.text }]}>{soon ? "Not open yet" : "Not available"}</Text>
      <Text style={[styles.emptyText, { color: colors.textMuted }]}>{error.message}</Text>
      {error.status === 403 && /verify/i.test(error.message) && (
        <TouchableOpacity style={styles.btn} onPress={() => router.push("/(auth)/kyc-verification" as any)}><Text style={styles.btnText}>Verify my identity</Text></TouchableOpacity>
      )}
      {onRetry && !soon && error.status !== 403 && (
        <TouchableOpacity style={styles.btn} onPress={onRetry}><Text style={styles.btnText}>Try again</Text></TouchableOpacity>
      )}
    </View>
  );
}

export default function Marketplace() {
  const router = useRouter();
  const { colors } = useTheme();
  const [q, setQ] = useState("");
  const [category, setCategory] = useState<string | null>(null);
  const searching = q.trim().length > 1 || !!category;
  const home = useQuery({ queryKey: ["market-home"], queryFn: marketHome, retry: false });
  const results = useQuery({
    queryKey: ["market-search", q.trim(), category], enabled: searching && !home.error, retry: false,
    queryFn: () => searchProducts({ q: q.trim() || undefined, category: category ?? undefined }),
  });

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={[styles.header, { borderBottomColor: colors.border }]}>
        <TouchableOpacity onPress={() => router.back()} style={styles.iconBtn} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color={colors.text} /></TouchableOpacity>
        <Text style={[styles.title, { color: colors.text }]}>Marketplace</Text>
        <TouchableOpacity onPress={() => router.push("/(screens)/marketplace-orders" as any)} style={styles.iconBtn} accessibilityLabel="My purchases">
          <Ionicons name="receipt-outline" size={22} color={colors.text} />
        </TouchableOpacity>
      </View>

      {home.error ? <Unavailable error={home.error as ApiError} onRetry={() => home.refetch()} /> : (
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled"
          refreshControl={<RefreshControl refreshing={home.isRefetching} onRefresh={() => home.refetch()} tintColor={PRIMARY} />}>
          <View style={[styles.search, { backgroundColor: colors.surface, borderColor: colors.border }]}>
            <Ionicons name="search" size={18} color={colors.textMuted} />
            <TextInput style={[styles.searchInput, { color: colors.text }]} placeholder="Search software, AI tools, courses…"
              placeholderTextColor={colors.textMuted} value={q} onChangeText={setQ} returnKeyType="search" accessibilityLabel="Search the marketplace" />
            {!!q && <TouchableOpacity onPress={() => setQ("")} accessibilityLabel="Clear"><Ionicons name="close-circle" size={18} color={colors.textMuted} /></TouchableOpacity>}
          </View>

          <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={{ gap: 8, paddingVertical: 12 }}>
            {(home.data?.categories ?? []).map((c) => {
              const on = category === c.slug;
              return (
                <TouchableOpacity key={c.slug} onPress={() => setCategory(on ? null : c.slug)} accessibilityRole="button" accessibilityState={{ selected: on }}
                  style={[styles.chip, { borderColor: on ? PRIMARY : colors.border, backgroundColor: on ? PRIMARY : colors.card }]}>
                  <Ionicons name={(c.icon as any) || "apps-outline"} size={14} color={on ? "#fff" : colors.textMuted} />
                  <Text style={{ color: on ? "#fff" : colors.text, fontWeight: "600", fontSize: 13 }}>{c.name}</Text>
                </TouchableOpacity>
              );
            })}
          </ScrollView>

          {home.isLoading && <ActivityIndicator size="large" color={PRIMARY} style={{ marginTop: 40 }} />}

          {searching ? (
            results.isLoading ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 30 }} /> :
            (results.data?.items.length ?? 0) === 0 ? (
              <View style={styles.empty}><Ionicons name="search-outline" size={36} color={colors.textMuted} />
                <Text style={[styles.emptyText, { color: colors.textMuted }]}>Nothing found. Try another word or category.</Text></View>
            ) : (
              <View style={{ gap: 10 }}>{results.data!.items.map((p) => <ProductTile key={p.id} p={p} wide />)}</View>
            )
          ) : home.data && (
            home.data.popular.length + home.data.newest.length === 0 ? (
              <View style={styles.empty}><Ionicons name="storefront-outline" size={40} color={colors.textMuted} />
                <Text style={[styles.emptyTitle, { color: colors.text }]}>The marketplace is opening</Text>
                <Text style={[styles.emptyText, { color: colors.textMuted }]}>Approved sellers are adding their products. Check back soon.</Text></View>
            ) : (
              <>
                <Row title="Featured" items={home.data.featured} />
                <Row title="Popular" items={home.data.popular} />
                <Row title="Recently added" items={home.data.newest} />
              </>
            )
          )}
        </ScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 12, paddingTop: 56, paddingBottom: 12, borderBottomWidth: 1 },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  title: { fontSize: 18, fontWeight: "700" },
  content: { padding: 16, paddingBottom: 48 },
  search: { flexDirection: "row", alignItems: "center", gap: 8, borderWidth: 1, borderRadius: 14, paddingHorizontal: 12, paddingVertical: 10 },
  searchInput: { flex: 1, fontSize: 15 },
  chip: { flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1, borderRadius: 20, paddingHorizontal: 12, paddingVertical: 7 },
  section: { fontSize: 17, fontWeight: "800", marginBottom: 10 },
  tile: { borderWidth: 1, borderRadius: 16, padding: 12, gap: 10 },
  tileNarrow: { width: 170 },
  tileWide: { flexDirection: "row", alignItems: "center" },
  logo: { width: 48, height: 48, borderRadius: 12, alignItems: "center", justifyContent: "center", overflow: "hidden" },
  logoImg: { width: 48, height: 48 },
  tileName: { fontSize: 15, fontWeight: "700" },
  tileSeller: { fontSize: 12, marginTop: 1 },
  tileMeta: { flexDirection: "row", alignItems: "center", gap: 8, marginTop: 6, flexWrap: "wrap" },
  price: { fontSize: 13, fontWeight: "700" },
  rating: { fontSize: 12 },
  empty: { alignItems: "center", gap: 10, padding: 28, marginTop: 30 },
  emptyTitle: { fontSize: 17, fontWeight: "700" },
  emptyText: { fontSize: 14, textAlign: "center", lineHeight: 20 },
  btn: { backgroundColor: PRIMARY, borderRadius: 12, paddingHorizontal: 18, paddingVertical: 11, marginTop: 6 },
  btnText: { color: "#fff", fontWeight: "700" },
});
