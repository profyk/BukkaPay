import { useState } from "react";
import {
  View, Text, TouchableOpacity, Pressable, ScrollView, TextInput, Modal, ActivityIndicator, StyleSheet, Image, Platform,
} from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useToast } from "../hooks/use-toast";
import {
  fetchBeneficiaries, addBeneficiary, updateBeneficiary, removeBeneficiary, lookupRecipient, looksLikePhone,
  type Beneficiary,
} from "../lib/api";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";
const GREEN = "#10B981";

function initials(name: string) {
  return name.split(" ").filter(Boolean).map((n) => n[0]).join("").toUpperCase().slice(0, 2) || "?";
}
const isPhotoAvatar = (a?: string | null) => !!a && (a.startsWith("data:") || a.startsWith("http"));

type Found = { name: string; username: string; walletId: string; avatar?: string | null; verified?: boolean };

export default function Beneficiaries() {
  const router = useRouter();
  const { toast } = useToast();
  const { colors, darkMode } = useTheme();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");

  // Add sheet
  const [adding, setAdding] = useState(false);
  const [identifier, setIdentifier] = useState("");
  const [nickname, setNickname] = useState("");
  const [finding, setFinding] = useState(false);
  const [found, setFound] = useState<Found | null>(null);
  const [findError, setFindError] = useState<string | null>(null);

  // Edit sheet
  const [editing, setEditing] = useState<Beneficiary | null>(null);
  const [editNickname, setEditNickname] = useState("");
  const [confirmRemove, setConfirmRemove] = useState(false);

  const { data: list = [], isLoading } = useQuery({ queryKey: ["beneficiaries"], queryFn: fetchBeneficiaries });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["beneficiaries"] });

  const closeAdd = () => { setAdding(false); setIdentifier(""); setNickname(""); setFound(null); setFindError(null); };
  const closeEdit = () => { setEditing(null); setConfirmRemove(false); };

  const find = async () => {
    const q = identifier.trim();
    if (!q) return;
    setFinding(true); setFound(null); setFindError(null);
    try {
      const r: any = await lookupRecipient(q);
      setFound({ name: r.name, username: r.username, walletId: r.walletId, avatar: r.avatar, verified: r.verified });
    } catch (e: any) {
      setFindError(e.message || "No BukkaPay user found");
    } finally {
      setFinding(false);
    }
  };

  const addMutation = useMutation({
    mutationFn: () => addBeneficiary(found!.walletId, nickname.trim() || undefined),
    onSuccess: (b) => { toast({ title: "Beneficiary saved", description: b.nickname || b.name }); refresh(); closeAdd(); },
    onError: (e: any) => toast({ title: "Couldn't save", description: e.message, variant: "destructive" }),
  });

  const updateMutation = useMutation({
    mutationFn: ({ id, changes }: { id: string; changes: { nickname?: string; isFavorite?: boolean } }) => updateBeneficiary(id, changes),
    onSuccess: () => { refresh(); },
    onError: (e: any) => toast({ title: "Couldn't update", description: e.message, variant: "destructive" }),
  });

  const removeMutation = useMutation({
    mutationFn: (id: string) => removeBeneficiary(id),
    onSuccess: () => { toast({ title: "Beneficiary removed" }); refresh(); closeEdit(); },
    onError: (e: any) => toast({ title: "Couldn't remove", description: e.message, variant: "destructive" }),
  });

  const needle = search.trim().toLowerCase();
  const shown = (list as Beneficiary[]).filter((b) => !needle || b.nickname.toLowerCase().includes(needle) ||
    b.name.toLowerCase().includes(needle) || b.username.toLowerCase().includes(needle));

  const send = (b: Beneficiary) => {
    if (!b.available || !b.walletId) {
      toast({ title: "Can't send to this account", description: "This account can't receive money right now.", variant: "destructive" });
      return;
    }
    router.push({ pathname: "/(screens)/send-money", params: { to: b.walletId, beneficiaryId: b.id } } as any);
  };

  const avatar = (name: string, color?: string, photo?: string | null, size = 48) => (
    <View style={[styles.avatar, { width: size, height: size, borderRadius: size / 2, backgroundColor: color || PRIMARY }]}>
      {isPhotoAvatar(photo)
        ? <Image source={{ uri: photo! }} style={{ width: size, height: size, borderRadius: size / 2 }} />
        : <Text style={styles.avatarText}>{initials(name)}</Text>}
    </View>
  );

  return (
    <View style={[styles.container, { backgroundColor: colors.background }]}>
      <View style={[styles.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => (router.canGoBack() ? router.back() : router.push("/(tabs)" as any))} style={styles.iconBtn} accessibilityLabel="Back">
          <Ionicons name="arrow-back" size={24} color="#fff" />
        </TouchableOpacity>
        <Text style={styles.headerTitle}>Beneficiaries</Text>
        <TouchableOpacity onPress={() => setAdding(true)} style={styles.iconBtn} accessibilityLabel="Add beneficiary">
          <Ionicons name="person-add" size={22} color="#fff" />
        </TouchableOpacity>
      </View>

      <ScrollView contentContainerStyle={styles.content}>
        <View style={[styles.searchBox, { backgroundColor: colors.surface, borderColor: colors.border }]}>
          <Ionicons name="search" size={18} color={colors.textMuted} style={{ marginRight: 8 }} />
          <TextInput
            placeholder="Search beneficiaries..."
            placeholderTextColor={colors.textMuted}
            value={search}
            onChangeText={setSearch}
            style={[styles.searchInput, { color: colors.text }]}
          />
        </View>

        {isLoading ? (
          <ActivityIndicator size="large" color={PRIMARY} style={{ marginTop: 40 }} />
        ) : shown.length === 0 ? (
          <View style={styles.emptyState}>
            <View style={[styles.emptyIcon, { backgroundColor: colors.primaryLight }]}>
              <Ionicons name="people-outline" size={36} color={PRIMARY} />
            </View>
            <Text style={[styles.emptyTitle, { color: colors.text }]}>{search ? "No beneficiaries found" : "No beneficiaries yet"}</Text>
            <Text style={[styles.emptySubtitle, { color: colors.textMuted }]}>
              {search ? "Try a different name" : "Save the people you pay — by mobile number, @username or wallet ID — and send to them in one tap."}
            </Text>
            {!search && (
              <TouchableOpacity style={[styles.primaryBtn, { marginTop: 18, paddingHorizontal: 24 }]} onPress={() => setAdding(true)}>
                <Ionicons name="person-add" size={18} color="#fff" />
                <Text style={styles.primaryBtnText}>Add beneficiary</Text>
              </TouchableOpacity>
            )}
          </View>
        ) : (
          shown.map((b) => (
            <View key={b.id} style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }, !b.available && { opacity: 0.55 }]}>
              <TouchableOpacity style={styles.cardMain} onPress={() => send(b)} accessibilityLabel={`Send to ${b.nickname || b.name}`}>
                {avatar(b.nickname || b.name, b.color, b.avatar)}
                <View style={{ flex: 1 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                    <Text style={[styles.name, { color: colors.text }]} numberOfLines={1}>{b.nickname || b.name}</Text>
                    {b.verified && <Ionicons name="checkmark-circle" size={14} color={GREEN} />}
                  </View>
                  <Text style={[styles.sub, { color: colors.textMuted }]} numberOfLines={1}>
                    {b.nickname && b.nickname !== b.name ? `${b.name} · ` : ""}@{b.username}
                  </Text>
                  <Text style={[styles.sub, { color: colors.textMuted }]} numberOfLines={1}>
                    {b.maskedPhone ? `${b.maskedPhone} · ` : ""}{b.available ? (b.lastPaidAt ? `Last paid ${new Date(b.lastPaidAt).toLocaleDateString()}` : "Not paid yet") : "Can't receive money right now"}
                  </Text>
                </View>
              </TouchableOpacity>
              <TouchableOpacity
                onPress={() => updateMutation.mutate({ id: b.id, changes: { isFavorite: !b.isFavorite } })}
                style={styles.smallBtn} accessibilityLabel={b.isFavorite ? "Remove from favourites" : "Add to favourites"}>
                <Ionicons name={b.isFavorite ? "star" : "star-outline"} size={20} color={b.isFavorite ? "#F59E0B" : colors.textMuted} />
              </TouchableOpacity>
              <TouchableOpacity onPress={() => { setEditing(b); setEditNickname(b.nickname || b.name); }} style={styles.smallBtn}
                accessibilityLabel={`Edit ${b.nickname || b.name}`}>
                <Ionicons name="ellipsis-vertical" size={18} color={colors.textMuted} />
              </TouchableOpacity>
            </View>
          ))
        )}
      </ScrollView>

      {/* Add */}
      <Modal visible={adding} transparent animationType="slide" onRequestClose={closeAdd}>
        <View style={styles.overlay}>
          <Pressable style={StyleSheet.absoluteFill} onPress={closeAdd} accessibilityLabel="Close" />
          <View style={[styles.sheet, { backgroundColor: colors.card }]}>
            <View style={styles.sheetHeader}>
              <Text style={[styles.sheetTitle, { color: colors.text }]}>Add beneficiary</Text>
              <TouchableOpacity onPress={closeAdd} accessibilityLabel="Close"><Ionicons name="close" size={24} color={colors.text} /></TouchableOpacity>
            </View>
            <Text style={[styles.label, { color: colors.text }]}>Mobile number, @username or wallet ID</Text>
            <TextInput
              placeholder="082 123 4567, @username or BKP-…"
              placeholderTextColor={colors.textMuted}
              value={identifier}
              onChangeText={(v) => { setIdentifier(v); setFound(null); setFindError(null); }}
              onSubmitEditing={find}
              autoCapitalize="none"
              autoCorrect={false}
              style={[styles.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.surface }]}
              accessibilityLabel="Beneficiary"
            />
            {findError && (
              <Text style={[styles.error, { color: darkMode ? "#FCA5A5" : "#B91C1C" }]}>
                {findError}{looksLikePhone(identifier) && /No BukkaPay user/.test(findError) ? " — you can still pay them with a claim link from Send Money." : ""}
              </Text>
            )}
            {found ? (
              <>
                <View style={[styles.found, { borderColor: GREEN, backgroundColor: darkMode ? "#0F2A20" : "#F0FDF4" }]}>
                  {avatar(found.name, undefined, found.avatar, 44)}
                  <View style={{ flex: 1 }}>
                    <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                      <Text style={[styles.name, { color: colors.text }]}>{found.name}</Text>
                      {found.verified && <Ionicons name="checkmark-circle" size={14} color={GREEN} />}
                    </View>
                    <Text style={[styles.sub, { color: colors.textMuted }]}>@{found.username} · {found.walletId}</Text>
                  </View>
                </View>
                <Text style={[styles.label, { color: colors.text, marginTop: 14 }]}>Nickname (optional)</Text>
                <TextInput
                  placeholder={found.name}
                  placeholderTextColor={colors.textMuted}
                  value={nickname}
                  onChangeText={setNickname}
                  maxLength={60}
                  style={[styles.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.surface }]}
                  accessibilityLabel="Nickname"
                />
                <TouchableOpacity style={[styles.primaryBtn, addMutation.isPending && { opacity: 0.6 }]} disabled={addMutation.isPending}
                  onPress={() => addMutation.mutate()}>
                  {addMutation.isPending ? <ActivityIndicator color="#fff" /> : <Text style={styles.primaryBtnText}>Save beneficiary</Text>}
                </TouchableOpacity>
              </>
            ) : (
              <TouchableOpacity style={[styles.primaryBtn, (!identifier.trim() || finding) && { opacity: 0.5 }]}
                disabled={!identifier.trim() || finding} onPress={find}>
                {finding ? <ActivityIndicator color="#fff" /> : (
                  <><Ionicons name="search" size={18} color="#fff" /><Text style={styles.primaryBtnText}>Find</Text></>
                )}
              </TouchableOpacity>
            )}
          </View>
        </View>
      </Modal>

      {/* Edit / remove */}
      <Modal visible={!!editing} transparent animationType="slide" onRequestClose={closeEdit}>
        <View style={styles.overlay}>
          <Pressable style={StyleSheet.absoluteFill} onPress={closeEdit} accessibilityLabel="Close" />
          {editing && (
            <View style={[styles.sheet, { backgroundColor: colors.card }]}>
              <View style={styles.sheetHeader}>
                <Text style={[styles.sheetTitle, { color: colors.text }]}>{editing.name}</Text>
                <TouchableOpacity onPress={closeEdit} accessibilityLabel="Close"><Ionicons name="close" size={24} color={colors.text} /></TouchableOpacity>
              </View>
              <Text style={[styles.sub, { color: colors.textMuted, marginBottom: 14 }]}>@{editing.username} · {editing.walletId}</Text>
              <Text style={[styles.label, { color: colors.text }]}>Nickname</Text>
              <TextInput
                value={editNickname}
                onChangeText={setEditNickname}
                maxLength={60}
                style={[styles.input, { borderColor: colors.border, color: colors.text, backgroundColor: colors.surface }]}
                accessibilityLabel="Nickname"
              />
              <TouchableOpacity
                style={[styles.primaryBtn, (!editNickname.trim() || updateMutation.isPending) && { opacity: 0.5 }]}
                disabled={!editNickname.trim() || updateMutation.isPending}
                onPress={() => updateMutation.mutate({ id: editing.id, changes: { nickname: editNickname.trim() } },
                  { onSuccess: () => { toast({ title: "Saved" }); closeEdit(); } })}>
                <Text style={styles.primaryBtnText}>Save</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[styles.primaryBtn, { backgroundColor: GREEN, marginTop: 10 }]} onPress={() => { const b = editing; closeEdit(); send(b); }}>
                <Ionicons name="send" size={16} color="#fff" />
                <Text style={styles.primaryBtnText}>Send money</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={[styles.removeBtn, { borderColor: "#EF4444", backgroundColor: confirmRemove ? "#EF4444" : "transparent" }]}
                disabled={removeMutation.isPending}
                onPress={() => (confirmRemove ? removeMutation.mutate(editing.id) : setConfirmRemove(true))}>
                <Text style={{ color: confirmRemove ? "#fff" : "#EF4444", fontWeight: "700" }}>
                  {removeMutation.isPending ? "Removing…" : confirmRemove ? "Tap again to remove" : "Remove beneficiary"}
                </Text>
              </TouchableOpacity>
            </View>
          )}
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  header: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    paddingTop: Platform.OS === "ios" ? 52 : 40, paddingBottom: 18, paddingHorizontal: 16,
  },
  headerTitle: { fontSize: 18, fontWeight: "700", color: "#fff" },
  iconBtn: { padding: 8, borderRadius: 20 },
  content: { padding: 16, paddingBottom: 100, gap: 10 },
  searchBox: { flexDirection: "row", alignItems: "center", borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, marginBottom: 4 },
  searchInput: { flex: 1, fontSize: 15 },
  emptyState: { paddingVertical: 48, alignItems: "center", paddingHorizontal: 24 },
  emptyIcon: { width: 72, height: 72, borderRadius: 22, alignItems: "center", justifyContent: "center", marginBottom: 14 },
  emptyTitle: { fontSize: 17, fontWeight: "700" },
  emptySubtitle: { fontSize: 13, marginTop: 6, textAlign: "center", lineHeight: 20 },
  card: { flexDirection: "row", alignItems: "center", borderRadius: 16, borderWidth: 1.5, paddingRight: 4 },
  cardMain: { flex: 1, flexDirection: "row", alignItems: "center", gap: 12, padding: 14 },
  avatar: { alignItems: "center", justifyContent: "center", overflow: "hidden" },
  avatarText: { fontSize: 16, fontWeight: "700", color: "#fff" },
  name: { fontSize: 15, fontWeight: "700", flexShrink: 1 },
  sub: { fontSize: 12, marginTop: 2 },
  smallBtn: { padding: 10 },
  overlay: { flex: 1, justifyContent: "flex-end", backgroundColor: "rgba(0,0,0,0.5)" },
  sheet: { borderTopLeftRadius: 24, borderTopRightRadius: 24, padding: 24, paddingBottom: 40 },
  sheetHeader: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginBottom: 16 },
  sheetTitle: { fontSize: 18, fontWeight: "700", flex: 1 },
  label: { fontSize: 14, fontWeight: "600", marginBottom: 8 },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 14, paddingVertical: 12, fontSize: 15, marginBottom: 12 },
  error: { fontSize: 13, marginBottom: 12 },
  found: { flexDirection: "row", alignItems: "center", gap: 12, padding: 12, borderRadius: 14, borderWidth: 1.5 },
  primaryBtn: { backgroundColor: PRIMARY, borderRadius: 12, paddingVertical: 15, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 8 },
  primaryBtnText: { fontSize: 16, fontWeight: "700", color: "#fff" },
  removeBtn: { marginTop: 10, borderWidth: 1.5, borderRadius: 12, paddingVertical: 14, alignItems: "center" },
});
