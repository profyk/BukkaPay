/**
 * Contributions: crowdfunding campaigns for funerals, church, weddings, events, school, medical…
 * Each campaign is a shareable link to the BukkaPay pay page. Anyone can give any amount: BukkaPay users
 * from their wallet, everyone else by card or bank. Every contribution lands straight in the organiser's
 * wallet (less BukkaPay's service fee), and contributors are always shown where the money lands.
 */
import { useState } from "react";
import {
  ActivityIndicator, Modal, ScrollView, Share, StyleSheet, Switch, Text, TextInput, TouchableOpacity, View,
} from "react-native";
import { useRouter } from "expo-router";
import { Ionicons } from "@expo/vector-icons";
import { useMutation, useQuery } from "@tanstack/react-query";
import * as Clipboard from "expo-clipboard";
import { useToast } from "../hooks/use-toast";
import { apiRequest, queryClient } from "../lib/queryClient";
import { useTheme } from "../lib/ThemeContext";

const PURPLE = "#7C3AED";

type Campaign = {
  id: string; title: string; description: string | null; type: string; typeLabel: string;
  beneficiaryNote: string | null; currency: string; raisedTotal: string; target: string | null;
  contributors: number; endsAt: string | null; open: boolean; suspended: boolean; feePercent: string;
  shareUrl: string; linkId: string; showTotal: boolean;
  contributionsList?: { name: string; amount: string; fee: string; net: string; method: string | null; at: string }[];
};
type LegacyGroup = { id: string; title: string; currentAmount: string; currency: string; paymentLinkId?: string | null; isActive?: boolean };

const TYPES: { value: string; label: string; icon: keyof typeof Ionicons.glyphMap }[] = [
  { value: "funeral", label: "Funeral", icon: "flower-outline" },
  { value: "church", label: "Church", icon: "home-outline" },
  { value: "wedding", label: "Wedding", icon: "heart-outline" },
  { value: "event", label: "Event", icon: "calendar-outline" },
  { value: "medical", label: "Medical", icon: "medkit-outline" },
  { value: "education", label: "School", icon: "school-outline" },
  { value: "community", label: "Community", icon: "people-outline" },
  { value: "emergency", label: "Emergency", icon: "alert-circle-outline" },
  { value: "other", label: "Other", icon: "ellipsis-horizontal" },
];
const DURATIONS = [3, 7, 14, 30, 60, 90];

const money = (ccy: string, v: string | number) => `${ccy} ${Number(v || 0).toFixed(2)}`;

function timeLeft(iso: string | null): string {
  if (!iso) return "";
  const ms = new Date(iso).getTime() - Date.now();
  if (ms <= 0) return "Ended";
  const h = Math.floor(ms / 3_600_000);
  if (h < 48) return `Ends in ${Math.max(1, h)}h`;
  return `Ends in ${Math.floor(h / 24)} days`;
}

async function shareCampaign(c: Campaign) {
  const ends = c.endsAt ? ` Open until ${new Date(c.endsAt).toLocaleDateString()}.` : "";
  await Share.share({
    message: `${c.title}\nContribute any amount securely with BukkaPay (wallet, card or bank).${ends}\n${c.shareUrl}`,
  });
}

export default function Contributions() {
  const { colors } = useTheme();
  const router = useRouter();
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const { data: campaigns, isLoading } = useQuery<Campaign[]>({
    queryKey: ["/api/campaigns"],
    queryFn: async () => (await apiRequest("GET", "/api/campaigns")).json(),
  });
  const { data: legacy } = useQuery<LegacyGroup[]>({
    queryKey: ["/api/contributions"],
    queryFn: async () => (await apiRequest("GET", "/api/contributions")).json(),
  });
  const older = (legacy || []).filter((g) => !g.paymentLinkId && Number(g.currentAmount) > 0);

  return (
    <View style={{ flex: 1, backgroundColor: colors.background }}>
      <ScrollView contentContainerStyle={{ padding: 20, paddingBottom: 60, gap: 14 }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: 12 }}>
          <TouchableOpacity onPress={() => router.back()} accessibilityLabel="Back">
            <Ionicons name="arrow-back" size={24} color={colors.text} />
          </TouchableOpacity>
          <Text style={{ fontSize: 22, fontWeight: "800", color: colors.text, flex: 1 }}>Contributions</Text>
        </View>
        <Text style={{ color: colors.textMuted, lineHeight: 20 }}>
          Raise money for a funeral, church, wedding or any cause. Share one link: people give any amount from their
          BukkaPay wallet, card or bank, and it lands straight in your wallet.
        </Text>
        <TouchableOpacity style={styles.primary} onPress={() => setCreating(true)}>
          <Ionicons name="add-circle-outline" size={20} color="#fff" />
          <Text style={styles.primaryText}>Start a contribution</Text>
        </TouchableOpacity>

        {isLoading && <ActivityIndicator color={PURPLE} />}
        {!isLoading && !campaigns?.length && (
          <Text style={{ color: colors.textMuted, textAlign: "center", marginTop: 20 }}>You haven't started any contributions yet.</Text>
        )}
        {(campaigns || []).map((c) => {
          const raised = Number(c.raisedTotal);
          const target = c.target ? Number(c.target) : 0;
          return (
            <TouchableOpacity key={c.id} onPress={() => setOpenId(c.id)}
              style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
                <Text style={{ color: PURPLE, fontWeight: "700", fontSize: 12 }}>{c.typeLabel.toUpperCase()}</Text>
                <Text style={{ fontSize: 12, fontWeight: "700", color: c.open ? "#16A34A" : "#DC2626" }}>
                  {c.suspended ? "Suspended" : c.open ? timeLeft(c.endsAt) : "Ended"}
                </Text>
              </View>
              <Text style={{ fontSize: 17, fontWeight: "800", color: colors.text }}>{c.title}</Text>
              <Text style={{ color: colors.text, fontWeight: "700" }}>
                {money(c.currency, raised)} raised{target ? ` of ${money(c.currency, target)}` : ""} · {c.contributors} contributions
              </Text>
              {target > 0 && (
                <View style={styles.track}><View style={[styles.fill, { width: `${Math.min(100, (raised / target) * 100)}%` as any }]} /></View>
              )}
              {c.open && (
                <View style={{ flexDirection: "row", gap: 10, marginTop: 4 }}>
                  <TouchableOpacity style={styles.smallBtn} onPress={() => shareCampaign(c)}>
                    <Ionicons name="share-social-outline" size={16} color={PURPLE} /><Text style={styles.smallBtnText}>Share</Text>
                  </TouchableOpacity>
                  <CopyButton url={c.shareUrl} />
                </View>
              )}
            </TouchableOpacity>
          );
        })}

        {older.length > 0 && (
          <>
            <Text style={{ fontWeight: "800", color: colors.text, marginTop: 10 }}>Older collections</Text>
            <Text style={{ color: colors.textMuted, fontSize: 12 }}>These still hold money. Open one to move it to your wallet.</Text>
            {older.map((g) => (
              <TouchableOpacity key={g.id} onPress={() => router.push(`/(screens)/contribution-detail?id=${g.id}` as any)}
                style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
                <Text style={{ fontWeight: "700", color: colors.text }}>{g.title}</Text>
                <Text style={{ color: colors.textMuted }}>{money(g.currency, g.currentAmount)} held</Text>
              </TouchableOpacity>
            ))}
          </>
        )}
      </ScrollView>

      <CreateCampaign visible={creating} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); setOpenId(id); }} />
      {openId && <CampaignDetail id={openId} onClose={() => setOpenId(null)} />}
    </View>
  );
}

function CopyButton({ url }: { url: string }) {
  const { toast } = useToast();
  return (
    <TouchableOpacity style={styles.smallBtn} onPress={async () => { await Clipboard.setStringAsync(url); toast({ title: "Link copied" }); }}>
      <Ionicons name="copy-outline" size={16} color={PURPLE} /><Text style={styles.smallBtnText}>Copy link</Text>
    </TouchableOpacity>
  );
}

function CreateCampaign({ visible, onClose, onCreated }: { visible: boolean; onClose: () => void; onCreated: (id: string) => void }) {
  const { colors } = useTheme();
  const { toast } = useToast();
  const [type, setType] = useState("funeral");
  const [title, setTitle] = useState("");
  const [forWhom, setForWhom] = useState("");
  const [description, setDescription] = useState("");
  const [target, setTarget] = useState("");
  const [days, setDays] = useState(14);
  const [currency, setCurrency] = useState<string | null>(null);
  const [showTotal, setShowTotal] = useState(true);
  const { data: cards } = useQuery<{ currency: string; walletType?: string }[]>({
    queryKey: ["/api/cards"], enabled: visible,
    queryFn: async () => (await apiRequest("GET", "/api/cards")).json(),
  });
  const currencies = Array.from(new Set((cards || []).filter((c) => c.walletType === "core_usd" || c.walletType === "local_sub").map((c) => c.currency)));
  const ccy = currency || currencies[0] || "";
  const create = useMutation({
    mutationFn: async () => {
      const end = new Date(Date.now() + days * 86_400_000);
      end.setHours(23, 59, 0, 0);
      const r = await apiRequest("POST", "/api/campaigns", {
        title: title.trim(), campaignType: type, currency: ccy, endDate: end.toISOString(),
        beneficiaryNote: forWhom.trim() || undefined, description: description.trim() || undefined,
        target: target.trim() || undefined, showTotal,
      });
      return r.json() as Promise<Campaign>;
    },
    onSuccess: async (c) => {
      queryClient.invalidateQueries({ queryKey: ["/api/campaigns"] });
      setTitle(""); setForWhom(""); setDescription(""); setTarget("");
      toast({ title: "Contribution link ready", description: "Share it with family, friends or your congregation." });
      onCreated(c.id);
    },
    onError: (e: any) => toast({ title: "Couldn't create it", description: e?.message, variant: "destructive" }),
  });
  const input = [styles.input, { borderColor: colors.border, color: colors.text }];
  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={{ padding: 20, gap: 10, paddingBottom: 60 }}>
        <View style={{ flexDirection: "row", alignItems: "center" }}>
          <Text style={{ flex: 1, fontSize: 20, fontWeight: "800", color: colors.text }}>Start a contribution</Text>
          <TouchableOpacity onPress={onClose} accessibilityLabel="Close"><Ionicons name="close" size={26} color={colors.text} /></TouchableOpacity>
        </View>
        <Text style={[styles.label, { color: colors.text }]}>What is it for?</Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          {TYPES.map((t) => (
            <TouchableOpacity key={t.value} onPress={() => setType(t.value)}
              style={[styles.chip, { borderColor: type === t.value ? PURPLE : colors.border, backgroundColor: type === t.value ? "#F5F3FF" : "transparent" }]}>
              <Ionicons name={t.icon} size={14} color={type === t.value ? PURPLE : colors.textMuted} />
              <Text style={{ color: type === t.value ? PURPLE : colors.text, fontWeight: "600" }}>{t.label}</Text>
            </TouchableOpacity>
          ))}
        </View>
        <Text style={[styles.label, { color: colors.text }]}>Title</Text>
        <TextInput style={input} value={title} onChangeText={setTitle} maxLength={100} placeholder="e.g. Funeral of Mr J. Moyo" placeholderTextColor={colors.textMuted} />
        <Text style={[styles.label, { color: colors.text }]}>Who is the money for? (optional)</Text>
        <TextInput style={input} value={forWhom} onChangeText={setForWhom} maxLength={300} placeholder="e.g. The Moyo family" placeholderTextColor={colors.textMuted} />
        <Text style={[styles.label, { color: colors.text }]}>Message to contributors (optional)</Text>
        <TextInput style={[input, { minHeight: 80, textAlignVertical: "top" }]} multiline value={description} onChangeText={setDescription} maxLength={4000}
          placeholder="Service details, how the money will be used…" placeholderTextColor={colors.textMuted} />
        <Text style={[styles.label, { color: colors.text }]}>Money lands in your wallet</Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          {currencies.map((c) => (
            <TouchableOpacity key={c} onPress={() => setCurrency(c)} style={[styles.chip, { borderColor: ccy === c ? PURPLE : colors.border }]}>
              <Text style={{ color: ccy === c ? PURPLE : colors.text, fontWeight: "700" }}>{c}</Text>
            </TouchableOpacity>
          ))}
        </View>
        <Text style={[styles.label, { color: colors.text }]}>Target (optional)</Text>
        <TextInput style={input} value={target} onChangeText={(t) => setTarget(t.replace(/[^0-9.]/g, ""))} keyboardType="decimal-pad"
          placeholder={`${ccy} 0.00 · people can give more`} placeholderTextColor={colors.textMuted} />
        <Text style={[styles.label, { color: colors.text }]}>Open for</Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8 }}>
          {DURATIONS.map((d) => (
            <TouchableOpacity key={d} onPress={() => setDays(d)} style={[styles.chip, { borderColor: days === d ? PURPLE : colors.border }]}>
              <Text style={{ color: days === d ? PURPLE : colors.text, fontWeight: "600" }}>{d} days</Text>
            </TouchableOpacity>
          ))}
        </View>
        <Text style={{ color: colors.textMuted, fontSize: 12 }}>
          The link stops taking money at the end of {new Date(Date.now() + days * 86_400_000).toLocaleDateString()}. Everyone who opens it sees this date.
        </Text>
        <View style={{ flexDirection: "row", alignItems: "center", marginTop: 6 }}>
          <Text style={{ flex: 1, color: colors.text }}>Show the amount raised on the link</Text>
          <Switch value={showTotal} onValueChange={setShowTotal} />
        </View>
        <View style={{ padding: 12, borderRadius: 12, backgroundColor: "#F5F3FF", marginTop: 6 }}>
          <Text style={{ color: "#5B21B6", fontSize: 13, lineHeight: 19 }}>
            Contributors see that the money goes to your BukkaPay wallet. BukkaPay keeps a small service fee from each
            contribution; the rest is yours immediately.
          </Text>
        </View>
        <TouchableOpacity style={[styles.primary, (create.isPending || !title.trim() || !ccy) && { opacity: 0.6 }]}
          disabled={create.isPending || !title.trim() || !ccy} onPress={() => create.mutate()}>
          <Text style={styles.primaryText}>{create.isPending ? "Creating…" : "Create contribution link"}</Text>
        </TouchableOpacity>
      </ScrollView>
    </Modal>
  );
}

function CampaignDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const { colors } = useTheme();
  const { toast } = useToast();
  const [confirmEnd, setConfirmEnd] = useState(false);
  const { data: c } = useQuery<Campaign>({
    queryKey: ["/api/campaigns", id],
    queryFn: async () => (await apiRequest("GET", `/api/campaigns/${id}`)).json(),
  });
  const end = useMutation({
    mutationFn: async () => (await apiRequest("POST", `/api/campaigns/${id}/close`)).json(),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["/api/campaigns"] });
      setConfirmEnd(false);
      toast({ title: "Contribution ended", description: "The link no longer takes money." });
    },
    onError: (e: any) => toast({ title: "Couldn't end it", description: e?.message, variant: "destructive" }),
  });
  const list = c?.contributionsList || [];
  const fees = list.reduce((s, x) => s + Number(x.fee), 0);
  const net = list.reduce((s, x) => s + Number(x.net), 0);
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <ScrollView style={{ backgroundColor: colors.background }} contentContainerStyle={{ padding: 20, gap: 12, paddingBottom: 60 }}>
        <View style={{ flexDirection: "row", alignItems: "center" }}>
          <Text style={{ flex: 1, fontSize: 20, fontWeight: "800", color: colors.text }} numberOfLines={2}>{c?.title || "Contribution"}</Text>
          <TouchableOpacity onPress={onClose} accessibilityLabel="Close"><Ionicons name="close" size={26} color={colors.text} /></TouchableOpacity>
        </View>
        {!c ? <ActivityIndicator color={PURPLE} /> : (
          <>
            <Text style={{ color: c.open ? "#16A34A" : "#DC2626", fontWeight: "700" }}>
              {c.suspended ? "Suspended by BukkaPay" : c.open ? `${timeLeft(c.endsAt)} · ${new Date(c.endsAt!).toLocaleString()}` : "Ended"}
            </Text>
            <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Row k="Raised" v={money(c.currency, c.raisedTotal)} colors={colors} bold />
              <Row k="BukkaPay fees" v={money(c.currency, fees)} colors={colors} />
              <Row k="Into your wallet" v={money(c.currency, net)} colors={colors} bold />
              <Row k="Contributions" v={String(c.contributors)} colors={colors} />
              {c.target && <Row k="Target" v={money(c.currency, c.target)} colors={colors} />}
            </View>
            {c.open && (
              <View style={{ flexDirection: "row", gap: 10 }}>
                <TouchableOpacity style={[styles.primary, { flex: 1 }]} onPress={() => shareCampaign(c)}>
                  <Ionicons name="share-social-outline" size={18} color="#fff" /><Text style={styles.primaryText}>Share link</Text>
                </TouchableOpacity>
                <CopyButton url={c.shareUrl} />
              </View>
            )}
            <Text style={{ color: colors.textMuted, fontSize: 12 }} selectable>{c.shareUrl}</Text>
            <Text style={{ fontWeight: "800", color: colors.text, marginTop: 6 }}>Who gave</Text>
            {!list.length && <Text style={{ color: colors.textMuted }}>No contributions yet. Share the link to get started.</Text>}
            {list.map((x, i) => (
              <View key={i} style={{ flexDirection: "row", paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: colors.border }}>
                <View style={{ flex: 1 }}>
                  <Text style={{ color: colors.text, fontWeight: "600" }}>{x.name}</Text>
                  <Text style={{ color: colors.textMuted, fontSize: 12 }}>
                    {new Date(x.at).toLocaleString()} · {x.method === "wallet" ? "BukkaPay wallet" : x.method === "card" ? "Card" : x.method === "stitch" || x.method === "bank" ? "Bank" : x.method || ""}
                  </Text>
                </View>
                <View style={{ alignItems: "flex-end" }}>
                  <Text style={{ color: colors.text, fontWeight: "700" }}>{money(c.currency, x.amount)}</Text>
                  <Text style={{ color: colors.textMuted, fontSize: 11 }}>you got {money(c.currency, x.net)}</Text>
                </View>
              </View>
            ))}
            {c.open && (confirmEnd ? (
              <View style={[styles.card, { borderColor: "#FCA5A5", backgroundColor: colors.card }]}>
                <Text style={{ color: colors.text }}>End this contribution now? The link will stop taking money. Money already received stays in your wallet.</Text>
                <View style={{ flexDirection: "row", gap: 10, marginTop: 8 }}>
                  <TouchableOpacity style={[styles.smallBtn, { borderColor: "#DC2626" }]} onPress={() => end.mutate()} disabled={end.isPending}>
                    <Text style={{ color: "#DC2626", fontWeight: "700" }}>{end.isPending ? "Ending…" : "End it"}</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={styles.smallBtn} onPress={() => setConfirmEnd(false)}><Text style={styles.smallBtnText}>Keep it open</Text></TouchableOpacity>
                </View>
              </View>
            ) : (
              <TouchableOpacity onPress={() => setConfirmEnd(true)} style={{ alignSelf: "center", marginTop: 10 }}>
                <Text style={{ color: "#DC2626", fontWeight: "700" }}>End contribution early</Text>
              </TouchableOpacity>
            ))}
          </>
        )}
      </ScrollView>
    </Modal>
  );
}

function Row({ k, v, colors, bold }: { k: string; v: string; colors: any; bold?: boolean }) {
  return (
    <View style={{ flexDirection: "row", justifyContent: "space-between", paddingVertical: 3 }}>
      <Text style={{ color: colors.textMuted }}>{k}</Text>
      <Text style={{ color: colors.text, fontWeight: bold ? "800" : "600" }}>{v}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  primary: { backgroundColor: PURPLE, borderRadius: 12, paddingVertical: 14, paddingHorizontal: 16, flexDirection: "row", gap: 8, alignItems: "center", justifyContent: "center" },
  primaryText: { color: "#fff", fontWeight: "700", fontSize: 15 },
  card: { borderWidth: 1, borderRadius: 16, padding: 14, gap: 6 },
  track: { height: 6, borderRadius: 3, backgroundColor: "#EDE9FE", overflow: "hidden" },
  fill: { height: 6, backgroundColor: PURPLE },
  smallBtn: { flexDirection: "row", gap: 6, alignItems: "center", borderWidth: 1, borderColor: "#DDD6FE", borderRadius: 10, paddingVertical: 8, paddingHorizontal: 12 },
  smallBtnText: { color: PURPLE, fontWeight: "700" },
  label: { fontWeight: "700", marginTop: 6 },
  input: { borderWidth: 1, borderRadius: 12, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15 },
  chip: { flexDirection: "row", gap: 6, alignItems: "center", borderWidth: 1, borderRadius: 20, paddingVertical: 6, paddingHorizontal: 12 },
});
