import { useCallback, useEffect, useState } from "react";
import { View, Text, TouchableOpacity, ScrollView, StyleSheet, ActivityIndicator, RefreshControl, Modal, Pressable } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import {
  fetchNotifications,
  markNotificationRead,
  markAllNotificationsRead,
  deleteNotification,
  clearAllNotifications,
} from "../lib/api";
import { enablePush, pushStatus, type PushStatus } from "../lib/push";

interface Notification {
  id: string;
  type: string;
  title: string;
  message: string;
  read: boolean;
  relatedId?: string;
  relatedType?: string;
  createdAt: string;
  url?: string;
}

function timeAgo(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

export default function Notifications() {
  const router = useRouter();
  const { toast } = useToast();
  const { colors } = useTheme();
  const qc = useQueryClient();
  const [push, setPush] = useState<PushStatus | null>(null);
  const [opened, setOpened] = useState<Notification | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  useEffect(() => { pushStatus().then(setPush); }, []);
  const turnOnPush = async () => {
    const s = await enablePush(true).catch(() => "unsupported" as PushStatus);
    setPush(s);
    if (s === "on") toast({ title: "Notifications on", description: "You'll get instant alerts on this device." });
    else router.push("/(screens)/notification-settings" as any);
  };

  const { data: notifications = [], isLoading, refetch, isRefetching } = useQuery<Notification[]>({
    queryKey: ["notifications"],
    queryFn: fetchNotifications,
  });

  const markReadMutation = useMutation({
    mutationFn: markNotificationRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const markAllMutation = useMutation({
    mutationFn: markAllNotificationsRead,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const deleteMutation = useMutation({
    mutationFn: deleteNotification,
    onMutate: async (id: string) => {
      await qc.cancelQueries({ queryKey: ["notifications"] });
      const prev = qc.getQueryData<Notification[]>(["notifications"]);
      qc.setQueryData<Notification[]>(["notifications"], (old = []) => old.filter((n) => n.id !== id));
      return { prev };
    },
    onError: (_err, _id, ctx: any) => {
      if (ctx?.prev) qc.setQueryData(["notifications"], ctx.prev);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const clearAllMutation = useMutation({
    mutationFn: clearAllNotifications,
    onSuccess: () => {
      qc.setQueryData(["notifications"], []);
      toast({ title: "Cleared", description: "All notifications cleared" });
    },
  });

  const getIconName = (type: string): keyof typeof Ionicons.glyphMap => {
    switch (type) {
      case "success": return "checkmark-circle";
      case "warning": return "alert-circle";
      case "alert": return "alert-circle";
      default: return "information-circle";
    }
  };

  const getIconColor = (type: string) => {
    switch (type) {
      case "success": return "#059669";
      case "warning": return "#D97706";
      case "alert": return "#DC2626";
      default: return "#2563EB";
    }
  };

  const getBgColor = (type: string) => {
    switch (type) {
      case "success": return "rgba(16,185,129,0.08)";
      case "warning": return "rgba(245,158,11,0.08)";
      case "alert": return "rgba(239,68,68,0.08)";
      default: return "rgba(59,130,246,0.08)";
    }
  };

  const getBorderColor = (type: string) => {
    switch (type) {
      case "success": return "rgba(16,185,129,0.25)";
      case "warning": return "rgba(245,158,11,0.25)";
      case "alert": return "rgba(239,68,68,0.25)";
      default: return "rgba(59,130,246,0.25)";
    }
  };

  const handleDelete = useCallback((id: string) => {
    deleteMutation.mutate(id);
  }, []);

  // Tapping a notification opens it in full; "Open" goes to the screen it's about.
  const handleOpen = useCallback((n: Notification) => {
    if (!n.read) markReadMutation.mutate(n.id);
    setOpened({ ...n, read: true });
  }, []);
  const RELATED: Record<string, string> = {
    marketplace_order: "/(screens)/marketplace-orders", refund_request: "/(screens)/marketplace-orders",
    subscription: "/(screens)/subscriptions", transaction: "/(screens)/transaction-slip", transfer: "/(tabs)/transfer",
    payout: "/(tabs)/transfer", refund: "/(tabs)/wallet", contribution: "/(screens)/contributions",
    payment_link: "/(screens)/payment-links", support: "/(screens)/help-center",
  };
  // A transaction opens its own slip (by id); without one, the full activity list.
  const slipFor = (n: Notification) =>
    n.relatedId ? `/(screens)/transaction-slip?id=${encodeURIComponent(n.relatedId)}` : "/(screens)/activity";
  const linkFor = (n: Notification) =>
    n.url && n.url !== "/notifications" ? n.url
      : n.relatedType === "transaction" ? slipFor(n)
      : (n.relatedType ? RELATED[n.relatedType] : undefined);

  const unreadCount = notifications.filter((n) => !n.read).length;

  return (
    <ScrollView
      style={[styles.container, { backgroundColor: colors.surface }]}
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={colors.primary} />}
    >
      <View style={styles.header}>
        <TouchableOpacity onPress={() => router.push("/(tabs)")} style={styles.backButton}>
          <Ionicons name="arrow-back" size={24} color={colors.text} />
        </TouchableOpacity>
        <Text style={[styles.headerTitle, { color: colors.text }]}>Notifications</Text>
        {notifications.length > 0 ? (
          <View style={styles.headerRight}>
            <TouchableOpacity onPress={() => router.push("/(screens)/notification-settings" as any)} accessibilityLabel="Notification settings">
              <Ionicons name="settings-outline" size={20} color={colors.text} />
            </TouchableOpacity>
            {unreadCount > 0 && (
              <TouchableOpacity onPress={() => markAllMutation.mutate()} style={styles.readAllBtn}>
                <Ionicons name="checkmark-done" size={14} color={colors.primary} />
                <Text style={[styles.readAllText, { color: colors.primary }]}>All read</Text>
              </TouchableOpacity>
            )}
            <TouchableOpacity onPress={() => setConfirmClear(true)} accessibilityLabel="Clear all notifications">
              <Text style={[styles.clearAllText, { color: colors.primary }]}>Clear</Text>
            </TouchableOpacity>
          </View>
        ) : (
          <TouchableOpacity onPress={() => router.push("/(screens)/notification-settings" as any)} accessibilityLabel="Notification settings" style={{ width: 80, alignItems: "flex-end" }}>
            <Ionicons name="settings-outline" size={20} color={colors.text} />
          </TouchableOpacity>
        )}
      </View>

      {(push === "off" || push === "needs-install") && (
        <View style={[styles.pushBanner, { backgroundColor: colors.card, borderColor: colors.primary }]}>
          <Ionicons name="notifications" size={22} color={colors.primary} />
          <View style={{ flex: 1 }}>
            <Text style={[styles.pushTitle, { color: colors.text }]}>Know the second money moves</Text>
            <Text style={[styles.pushText, { color: colors.textMuted }]}>
              {push === "needs-install" ? "On iPhone, add BukkaPay to your Home Screen (Share → Add to Home Screen) to get alerts." : "Get an alert for every payment in and out, and every card payment."}
            </Text>
          </View>
          {push === "off" && (
            <TouchableOpacity onPress={turnOnPush} style={[styles.pushBtn, { backgroundColor: colors.primary }]}>
              <Text style={styles.pushBtnText}>Turn on</Text>
            </TouchableOpacity>
          )}
        </View>
      )}

      {isLoading ? (
        <View style={styles.loadingState}>
          <ActivityIndicator size="large" color={colors.primary} />
          <Text style={[styles.loadingText, { color: colors.text }]}>Loading notifications...</Text>
        </View>
      ) : notifications.length === 0 ? (
        <View style={styles.emptyState}>
          <View style={[styles.emptyIcon, { backgroundColor: colors.card }]}>
            <Ionicons name="notifications-off" size={32} color={colors.textMuted} />
          </View>
          <Text style={[styles.emptyTitle, { color: colors.text }]}>No Notifications</Text>
          <Text style={[styles.emptySubtitle, { color: colors.textMuted }]}>You're all caught up! Notifications will appear here as you use the app.</Text>
        </View>
      ) : (
        <>
          {unreadCount > 0 && (
            <View style={styles.unreadBadge}>
              <Ionicons name="notifications" size={16} color="#2563EB" />
              <Text style={styles.unreadText}>
                {unreadCount} unread notification{unreadCount !== 1 ? "s" : ""}
              </Text>
            </View>
          )}

          {notifications.map((notification) => (
            <TouchableOpacity
              key={notification.id}
              onPress={() => handleOpen(notification)}
              style={[
                styles.notificationCard,
                {
                  backgroundColor: getBgColor(notification.type),
                  borderColor: notification.read ? getBorderColor(notification.type) : colors.primary,
                  borderWidth: notification.read ? 1 : 1.5,
                },
              ]}
            >
              <View style={styles.notificationRow}>
                <Ionicons name={getIconName(notification.type)} size={24} color={getIconColor(notification.type)} style={{ marginTop: 2 }} />
                <View style={styles.notificationContent}>
                  <View style={styles.notificationTitleRow}>
                    <View style={{ flex: 1 }}>
                      <Text style={[styles.notificationTitle, { color: colors.text }]}>{notification.title}</Text>
                      <Text style={[styles.notificationMessage, { color: colors.text, opacity: 0.7 }]} numberOfLines={2}>{notification.message}</Text>
                    </View>
                    {!notification.read && <View style={[styles.unreadDot, { backgroundColor: colors.primary }]} />}
                  </View>
                  <Text style={[styles.notificationTime, { color: colors.textMuted }]}>{timeAgo(notification.createdAt)}</Text>
                  <View style={styles.actionRow}>
                    {notification.relatedType === "transaction" && (
                      <TouchableOpacity
                        onPress={() => router.push(slipFor(notification) as any)}
                        style={styles.getSlipButton}
                      >
                        <Ionicons name="download" size={14} color="#FFFFFF" />
                        <Text style={styles.getSlipText}>Get Slip</Text>
                      </TouchableOpacity>
                    )}
                    <TouchableOpacity onPress={() => handleDelete(notification.id)} style={styles.deleteButton} accessibilityLabel="Delete notification">
                      <Ionicons name="trash" size={16} color={colors.textMuted} />
                    </TouchableOpacity>
                  </View>
                </View>
              </View>
            </TouchableOpacity>
          ))}
        </>
      )}
      <Modal visible={!!opened} transparent animationType="slide" onRequestClose={() => setOpened(null)}>
        <View style={styles.sheetWrap}>
          <Pressable style={StyleSheet.absoluteFill} onPress={() => setOpened(null)} accessibilityLabel="Close" />
          {opened && (
            <View style={[styles.sheet, { backgroundColor: colors.card }]}>
              <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                <Ionicons name={getIconName(opened.type)} size={26} color={getIconColor(opened.type)} />
                <Text style={[styles.sheetTitle, { color: colors.text }]}>{opened.title}</Text>
              </View>
              <Text style={[styles.notificationTime, { color: colors.textMuted }]}>
                {new Date(opened.createdAt).toLocaleString()}
              </Text>
              <ScrollView style={{ maxHeight: 320 }}>
                <Text selectable style={[styles.sheetBody, { color: colors.text }]}>{opened.message}</Text>
              </ScrollView>
              <View style={styles.sheetActions}>
                {linkFor(opened) && (
                  <TouchableOpacity style={[styles.sheetBtn, { backgroundColor: colors.primary }]}
                    onPress={() => { const to = linkFor(opened)!; setOpened(null); router.push(to as any); }}>
                    <Text style={styles.sheetBtnText}>Open</Text>
                  </TouchableOpacity>
                )}
                <TouchableOpacity style={[styles.sheetBtn, { backgroundColor: "#DC2626" }]}
                  onPress={() => { handleDelete(opened.id); setOpened(null); }}>
                  <Text style={styles.sheetBtnText}>Delete</Text>
                </TouchableOpacity>
                <TouchableOpacity style={[styles.sheetBtn, { borderWidth: 1, borderColor: colors.border }]} onPress={() => setOpened(null)}>
                  <Text style={[styles.sheetBtnText, { color: colors.text }]}>Close</Text>
                </TouchableOpacity>
              </View>
            </View>
          )}
        </View>
      </Modal>

      <Modal visible={confirmClear} transparent animationType="fade" onRequestClose={() => setConfirmClear(false)}>
        <View style={styles.sheetWrap}>
          <Pressable style={StyleSheet.absoluteFill} onPress={() => setConfirmClear(false)} accessibilityLabel="Cancel" />
          <View style={[styles.sheet, { backgroundColor: colors.card }]}>
            <Text style={[styles.sheetTitle, { color: colors.text }]}>Delete all notifications?</Text>
            <Text style={[styles.sheetBody, { color: colors.textMuted }]}>This can't be undone. Your transactions and receipts are not affected.</Text>
            <View style={styles.sheetActions}>
              <TouchableOpacity style={[styles.sheetBtn, { backgroundColor: "#DC2626" }]}
                onPress={() => { clearAllMutation.mutate(); setConfirmClear(false); }}>
                <Text style={styles.sheetBtnText}>Delete all</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[styles.sheetBtn, { borderWidth: 1, borderColor: colors.border }]} onPress={() => setConfirmClear(false)}>
                <Text style={[styles.sheetBtnText, { color: colors.text }]}>Cancel</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  content: { paddingBottom: 100, paddingHorizontal: 24 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16 },
  backButton: { padding: 8, borderRadius: 20 },
  headerTitle: { fontSize: 18, fontWeight: "700" },
  headerRight: { flexDirection: "row", alignItems: "center", gap: 12 },
  readAllBtn: { flexDirection: "row", alignItems: "center", gap: 4 },
  readAllText: { fontSize: 13, fontWeight: "600" },
  clearAllText: { fontSize: 14, fontWeight: "600" },
  loadingState: { paddingVertical: 80, alignItems: "center", gap: 12 },
  loadingText: { fontSize: 14, opacity: 0.6 },
  unreadBadge: { flexDirection: "row", alignItems: "center", gap: 8, backgroundColor: "rgba(59,130,246,0.1)", borderWidth: 1, borderColor: "rgba(59,130,246,0.3)", borderRadius: 12, padding: 12, marginBottom: 16 },
  unreadText: { fontSize: 14, fontWeight: "600", color: "#2563EB" },
  notificationCard: { padding: 16, borderRadius: 16, marginBottom: 12 },
  notificationRow: { flexDirection: "row", gap: 12 },
  notificationContent: { flex: 1 },
  notificationTitleRow: { flexDirection: "row", justifyContent: "space-between", gap: 8 },
  notificationTitle: { fontSize: 14, fontWeight: "600", marginBottom: 4 },
  notificationMessage: { fontSize: 14 },
  unreadDot: { width: 8, height: 8, borderRadius: 4, marginTop: 8 },
  notificationTime: { fontSize: 12, color: "#6B7280", marginTop: 8 },
  actionRow: { flexDirection: "row", alignItems: "center", gap: 8, marginTop: 12 },
  getSlipButton: { flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: 12, paddingVertical: 6, borderRadius: 8, backgroundColor: "#2563EB" },
  getSlipText: { fontSize: 12, fontWeight: "600", color: "#FFFFFF" },
  deleteButton: { padding: 6, borderRadius: 8 },
  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.45)" },
  sheet: { borderTopLeftRadius: 22, borderTopRightRadius: 22, padding: 20, gap: 10, paddingBottom: 34 },
  sheetTitle: { fontSize: 18, fontWeight: "800", flex: 1 },
  sheetBody: { fontSize: 15, lineHeight: 22 },
  sheetActions: { flexDirection: "row", gap: 10, marginTop: 8, flexWrap: "wrap" },
  sheetBtn: { borderRadius: 12, paddingHorizontal: 18, paddingVertical: 12 },
  sheetBtnText: { color: "#FFFFFF", fontWeight: "700" },
  pushBanner: { flexDirection: "row", alignItems: "center", gap: 12, borderWidth: 1.5, borderRadius: 16, padding: 14, marginBottom: 16 },
  pushTitle: { fontSize: 14, fontWeight: "700" },
  pushText: { fontSize: 13, lineHeight: 18, marginTop: 2 },
  pushBtn: { borderRadius: 10, paddingVertical: 8, paddingHorizontal: 14 },
  pushBtnText: { color: "#fff", fontWeight: "700", fontSize: 13 },
  emptyState: { paddingVertical: 64, alignItems: "center" },
  emptyIcon: { width: 64, height: 64, borderRadius: 32, alignItems: "center", justifyContent: "center", marginBottom: 16 },
  emptyTitle: { fontSize: 18, fontWeight: "600", marginBottom: 8 },
  emptySubtitle: { fontSize: 14, color: "#6B7280", textAlign: "center", paddingHorizontal: 24 },
});
