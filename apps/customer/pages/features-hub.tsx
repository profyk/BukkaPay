/**
 * Explore Features — the entry point to the BukkaPay ecosystem (app bar menu and "More").
 * The server decides what each person can use (GET /api/features/explore): status, country,
 * currency, verification level and platform. A card that isn't available explains why and,
 * where it helps, offers the next step (e.g. verify your identity). Nothing "coming soon"
 * pretends to work.
 */
import { useState } from "react";
import { ActivityIndicator, Modal, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { fetchExplore, type ExploreCard, type FeatureStatus } from "../lib/api";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";

const BADGE: Record<FeatureStatus, { label: string; bg: string; fg: string } | null> = {
  available: null,
  coming_soon: { label: "Coming soon", bg: "rgba(99,102,241,0.14)", fg: "#4F46E5" },
  temporarily_unavailable: { label: "Unavailable", bg: "rgba(245,158,11,0.16)", fg: "#B45309" },
  verification_required: { label: "Verify to unlock", bg: "rgba(14,165,233,0.15)", fg: "#0369A1" },
  not_available_in_country: { label: "Not in your country", bg: "rgba(100,116,139,0.15)", fg: "#475569" },
  not_available_on_platform: { label: "Not in this app", bg: "rgba(100,116,139,0.15)", fg: "#475569" },
};

const TINTS = ["#7C3AED", "#0EA5E9", "#10B981", "#F59E0B", "#EC4899", "#2563EB"];

export default function FeaturesHub() {
  const router = useRouter();
  const { colors, darkMode } = useTheme();
  const [notice, setNotice] = useState<{ title: string; message: string; verify?: boolean } | null>(null);
  const { data: sections, isLoading, isError, refetch, isRefetching } = useQuery({
    queryKey: ["explore-features"], queryFn: fetchExplore, staleTime: 60_000,
  });

  const open = (card: ExploreCard) => {
    if (card.status === "available") {
      router.push(card.route as any);
      return;
    }
    setNotice({ title: card.title, message: card.message || "Not available yet.", verify: card.status === "verification_required" });
  };

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={[styles.header, { borderBottomColor: colors.border }]}>
        <TouchableOpacity onPress={() => router.back()} style={styles.backButton} accessibilityLabel="Back">
          <Ionicons name="arrow-back" size={24} color={colors.text} />
        </TouchableOpacity>
        <Text style={[styles.headerTitle, { color: colors.text }]}>Explore Features</Text>
        <View style={{ width: 40 }} />
      </View>

      <ScrollView contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={PRIMARY} />}>
        <View style={[styles.hero, { backgroundColor: darkMode ? "#1E1B4B" : "#F5F3FF" }]}>
          <Text style={[styles.heroTitle, { color: darkMode ? "#EDE9FE" : "#3B0764" }]}>Powering your digital world</Text>
          <Text style={[styles.heroSub, { color: darkMode ? "#C4B5FD" : "#6D28D9" }]}>
            Payments, commerce and global services — in one BukkaPay account.
          </Text>
        </View>

        {isLoading && <ActivityIndicator size="large" color={PRIMARY} style={{ marginTop: 40 }} />}
        {isError && (
          <View style={styles.empty}>
            <Ionicons name="cloud-offline-outline" size={36} color={colors.textMuted} />
            <Text style={[styles.emptyText, { color: colors.textMuted }]}>We couldn't load features. Check your connection.</Text>
            <TouchableOpacity onPress={() => refetch()} style={styles.retry}><Text style={styles.retryText}>Try again</Text></TouchableOpacity>
          </View>
        )}

        {(sections ?? []).map((section, si) => (
          <View key={section.title} style={{ marginTop: 22 }}>
            <Text style={[styles.sectionTitle, { color: colors.textMuted }]}>{section.title.toUpperCase()}</Text>
            {section.cards.map((card, ci) => {
              const tint = TINTS[(si + ci) % TINTS.length];
              const badge = BADGE[card.status];
              const dim = card.status !== "available";
              return (
                <TouchableOpacity key={card.title} onPress={() => open(card)} activeOpacity={0.8}
                  accessibilityRole="button" accessibilityLabel={`${card.title}${badge ? `, ${badge.label}` : ""}`}
                  style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
                  <View style={[styles.icon, { backgroundColor: tint + (darkMode ? "33" : "1A") }, dim && { opacity: 0.6 }]}>
                    <Ionicons name={card.icon as any} size={24} color={tint} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <View style={styles.titleRow}>
                      <Text style={[styles.cardTitle, { color: colors.text }]} numberOfLines={1}>{card.title}</Text>
                      {badge && <View style={[styles.badge, { backgroundColor: badge.bg }]}><Text style={[styles.badgeText, { color: badge.fg }]}>{badge.label}</Text></View>}
                    </View>
                    <Text style={[styles.cardDesc, { color: colors.textMuted }]} numberOfLines={2}>{card.description}</Text>
                  </View>
                  <Ionicons name={dim ? "information-circle-outline" : "chevron-forward"} size={20} color={colors.textMuted} />
                </TouchableOpacity>
              );
            })}
          </View>
        ))}

      </ScrollView>
      <Modal visible={!!notice} transparent animationType="fade" onRequestClose={() => setNotice(null)}>
        <Pressable style={styles.backdrop} onPress={() => setNotice(null)} />
        <View style={styles.center} pointerEvents="box-none">
          {notice && (
          <View style={[styles.notice, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <Text style={[styles.cardTitle, { color: colors.text }]}>{notice.title}</Text>
            <Text style={[styles.cardDesc, { color: colors.textMuted, marginTop: 4 }]}>{notice.message}</Text>
            <View style={{ flexDirection: "row", gap: 10, marginTop: 12 }}>
              {notice.verify && (
                <TouchableOpacity style={styles.retry} onPress={() => { setNotice(null); router.push("/(auth)/kyc-verification" as any); }}>
                  <Text style={styles.retryText}>Verify my identity</Text>
                </TouchableOpacity>
              )}
              <TouchableOpacity onPress={() => setNotice(null)} style={[styles.retry, { backgroundColor: "transparent", borderWidth: 1, borderColor: colors.border }]}>
                <Text style={[styles.retryText, { color: colors.text }]}>OK</Text>
              </TouchableOpacity>
            </View>
          </View>
        )}
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingHorizontal: 16, paddingTop: 56, paddingBottom: 14, borderBottomWidth: 1 },
  backButton: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { fontSize: 18, fontWeight: "700" },
  content: { padding: 16, paddingBottom: 48 },
  hero: { borderRadius: 20, padding: 18 },
  heroTitle: { fontSize: 20, fontWeight: "800" },
  heroSub: { fontSize: 14, marginTop: 4, lineHeight: 20 },
  sectionTitle: { fontSize: 12, fontWeight: "800", letterSpacing: 0.8, marginBottom: 8, marginLeft: 4 },
  card: { flexDirection: "row", alignItems: "center", gap: 14, padding: 14, borderRadius: 16, borderWidth: 1, marginBottom: 10 },
  icon: { width: 46, height: 46, borderRadius: 14, alignItems: "center", justifyContent: "center" },
  titleRow: { flexDirection: "row", alignItems: "center", gap: 8, flexWrap: "wrap" },
  cardTitle: { fontSize: 15, fontWeight: "700" },
  cardDesc: { fontSize: 13, lineHeight: 18, marginTop: 2 },
  badge: { borderRadius: 8, paddingHorizontal: 7, paddingVertical: 2 },
  badgeText: { fontSize: 10, fontWeight: "800" },
  empty: { alignItems: "center", gap: 10, marginTop: 40 },
  emptyText: { fontSize: 14, textAlign: "center" },
  retry: { backgroundColor: PRIMARY, borderRadius: 12, paddingHorizontal: 16, paddingVertical: 10 },
  retryText: { color: "#FFFFFF", fontWeight: "700" },
  notice: { width: "100%", maxWidth: 420, borderRadius: 16, borderWidth: 1, padding: 18 },
  backdrop: { ...StyleSheet.absoluteFillObject, backgroundColor: "rgba(0,0,0,0.45)" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 24 },
});
