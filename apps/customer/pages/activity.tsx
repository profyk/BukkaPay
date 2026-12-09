/**
 * Activity: every transaction on the customer's wallets, newest first, grouped by day. Search, money in / out and
 * per-wallet filters run on the server; pull to refresh; more loads as you scroll. Tapping a row opens its slip.
 */
import { useMemo, useState } from "react";
import { ActivityIndicator, RefreshControl, SectionList, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ACTIVITY_PAGE, fetchActivity, fetchCards, type ActivityFilter, type ActivityItem } from "../lib/api";
import { ActivityRow } from "../components/TransactionList";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";

function dayLabel(iso: string): string {
  const d = new Date(iso), today = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(today) - start(d)) / 86_400_000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  return d.toLocaleDateString("en-ZA", { weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() !== today.getFullYear() ? { year: "numeric" } : {}) });
}

export default function Activity() {
  const router = useRouter();
  const { colors } = useTheme();
  const [direction, setDirection] = useState<ActivityFilter["direction"]>();
  const [cardId, setCardId] = useState<string | undefined>();
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const cards = useQuery({ queryKey: ["cards"], queryFn: fetchCards });
  const filter: ActivityFilter = { direction, cardId, q };

  const list = useInfiniteQuery({
    queryKey: ["activity", filter],
    queryFn: ({ pageParam }) => fetchActivity(pageParam as number, filter),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.length < ACTIVITY_PAGE ? undefined : pages.length * ACTIVITY_PAGE),
  });

  const sections = useMemo(() => {
    const out: { title: string; data: ActivityItem[] }[] = [];
    for (const t of list.data?.pages.flat() ?? []) {
      const title = dayLabel(t.createdAt);
      if (out.length && out[out.length - 1].title === title) out[out.length - 1].data.push(t);
      else out.push({ title, data: [t] });
    }
    return out;
  }, [list.data]);

  const chip = (label: string, on: boolean, onPress: () => void) => (
    <TouchableOpacity key={label} onPress={onPress} accessibilityRole="button" accessibilityState={{ selected: on }}
      style={[styles.chip, { backgroundColor: on ? PRIMARY : colors.surface }]}>
      <Text style={{ color: on ? "#fff" : colors.textSecondary, fontWeight: "700", fontSize: 13 }}>{label}</Text>
    </TouchableOpacity>
  );
  const wallets: any[] = cards.data ?? [];

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={styles.header}>
        <TouchableOpacity onPress={() => (router.canGoBack() ? router.back() : router.replace("/(tabs)" as any))}
          style={styles.iconBtn} accessibilityLabel="Back">
          <Ionicons name="arrow-back" size={24} color={colors.text} />
        </TouchableOpacity>
        <Text style={[styles.headerTitle, { color: colors.text }]}>Activity</Text>
        <View style={styles.iconBtn} />
      </View>

      <View style={styles.filters}>
        <View style={[styles.search, { backgroundColor: colors.surface }]}>
          <Ionicons name="search" size={18} color={colors.textMuted} />
          <TextInput value={search} onChangeText={setSearch} onSubmitEditing={() => setQ(search)} returnKeyType="search"
            placeholder="Search payments" placeholderTextColor={colors.textMuted} style={[styles.searchInput, { color: colors.text }]}
            accessibilityLabel="Search payments" />
          {!!search && (
            <TouchableOpacity onPress={() => { setSearch(""); setQ(""); }} accessibilityLabel="Clear search">
              <Ionicons name="close-circle" size={18} color={colors.textMuted} />
            </TouchableOpacity>
          )}
        </View>
        <View style={styles.chips}>
          {chip("All", !direction, () => setDirection(undefined))}
          {chip("Money in", direction === "in", () => setDirection("in"))}
          {chip("Money out", direction === "out", () => setDirection("out"))}
        </View>
        {wallets.length > 1 && (
          <View style={styles.chips}>
            {chip("All wallets", !cardId, () => setCardId(undefined))}
            {wallets.map((w) => chip(w.currency, cardId === w.id, () => setCardId(w.id)))}
          </View>
        )}
      </View>

      {list.isLoading ? <ActivityIndicator style={{ marginTop: 40 }} color={PRIMARY} /> : list.isError ? (
        <View style={styles.center}>
          <Text style={{ color: colors.textMuted, textAlign: "center" }}>{(list.error as Error).message}</Text>
          <TouchableOpacity style={styles.retry} onPress={() => list.refetch()}><Text style={styles.retryText}>Try again</Text></TouchableOpacity>
        </View>
      ) : (
        <SectionList
          sections={sections}
          keyExtractor={(t) => t.id}
          contentContainerStyle={styles.listContent}
          stickySectionHeadersEnabled
          refreshControl={<RefreshControl refreshing={list.isRefetching && !list.isFetchingNextPage} onRefresh={() => list.refetch()} tintColor={PRIMARY} />}
          onEndReachedThreshold={0.4}
          onEndReached={() => { if (list.hasNextPage && !list.isFetchingNextPage) list.fetchNextPage(); }}
          renderSectionHeader={({ section }) => (
            <Text style={[styles.day, { color: colors.textMuted, backgroundColor: colors.background }]}>{section.title}</Text>
          )}
          renderItem={({ item }) => (
            <ActivityRow tx={item} onPress={() => router.push({ pathname: "/(screens)/transaction-slip", params: { id: item.id } } as any)} />
          )}
          ListEmptyComponent={
            <View style={styles.center}>
              <Ionicons name="receipt-outline" size={40} color={colors.textMuted} />
              <Text style={{ color: colors.textMuted, textAlign: "center" }}>
                {q || direction || cardId ? "Nothing matches these filters." : "No transactions yet. Add money or receive a payment to get started."}
              </Text>
            </View>
          }
          ListFooterComponent={list.isFetchingNextPage ? <ActivityIndicator style={{ marginVertical: 16 }} color={PRIMARY} /> : null}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 16, paddingTop: 52, paddingBottom: 8 },
  headerTitle: { fontSize: 20, fontWeight: "800" },
  iconBtn: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  filters: { paddingHorizontal: 20, gap: 10, paddingBottom: 8 },
  search: { flexDirection: "row", alignItems: "center", gap: 8, borderRadius: 14, paddingHorizontal: 12, height: 44 },
  searchInput: { flex: 1, fontSize: 15 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: { paddingHorizontal: 14, paddingVertical: 7, borderRadius: 999 },
  listContent: { paddingHorizontal: 20, paddingBottom: 100 },
  day: { fontSize: 13, fontWeight: "700", paddingTop: 16, paddingBottom: 8, textTransform: "uppercase", letterSpacing: 0.5 },
  center: { alignItems: "center", gap: 12, padding: 32, marginTop: 24 },
  retry: { backgroundColor: PRIMARY, paddingHorizontal: 18, paddingVertical: 10, borderRadius: 12 },
  retryText: { color: "#fff", fontWeight: "700" },
});
