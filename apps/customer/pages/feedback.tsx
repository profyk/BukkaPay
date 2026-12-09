/** Tell BukkaPay: ideas, bugs, complaints and praise — and see the team's replies. */
import { useState } from "react";
import { RefreshControl, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter } from "expo-router";
import { useQuery } from "@tanstack/react-query";
import { format } from "date-fns";
import { askForRating, myFeedback, sendFeedback, type FeedbackKind } from "../lib/feedback";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";

const PRIMARY = "#7C3AED";
const KINDS: { kind: FeedbackKind; label: string; icon: keyof typeof Ionicons.glyphMap; hint: string }[] = [
  { kind: "idea", label: "Idea", icon: "bulb-outline", hint: "What should BukkaPay do next?" },
  { kind: "bug", label: "Something's broken", icon: "bug-outline", hint: "What happened, on which screen, and what you expected." },
  { kind: "complaint", label: "Complaint", icon: "sad-outline", hint: "Tell us what went wrong — we'll make it right." },
  { kind: "praise", label: "Praise", icon: "heart-outline", hint: "What do you love? We'll do more of it." },
];
const STATUS: Record<string, string> = { new: "Received", triaged: "Being looked at", planned: "Planned", done: "Done", wont_fix: "Closed" };

export default function Feedback() {
  const router = useRouter();
  const { colors } = useTheme();
  const { toast } = useToast();
  const [kind, setKind] = useState<FeedbackKind>("idea");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const { data = [], refetch, isRefetching } = useQuery({ queryKey: ["my-feedback"], queryFn: myFeedback });
  const send = async () => {
    setBusy(true);
    try { const r = await sendFeedback({ kind, message: message.trim(), context: { screen: "feedback" } }); setMessage(""); refetch(); toast({ title: r.thanks }); }
    catch (e: any) { toast({ title: "Couldn't send", description: e.message, variant: "destructive" }); }
    finally { setBusy(false); }
  };
  const hint = KINDS.find((k) => k.kind === kind)?.hint;
  return (
    <View style={[st.container, { backgroundColor: colors.background }]}>
      <View style={[st.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => router.back()} style={st.back} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color="#fff" /></TouchableOpacity>
        <Text style={st.headerTitle}>Feedback</Text>
        <View style={{ width: 40 }} />
      </View>
      <ScrollView contentContainerStyle={st.body} keyboardShouldPersistTaps="handled" refreshControl={<RefreshControl refreshing={isRefetching} onRefresh={refetch} tintColor={PRIMARY} />}>
        <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[st.title, { color: colors.text }]}>Help us build BukkaPay</Text>
          <Text style={{ color: colors.textMuted }}>Every message goes straight to the team. We reply in the app.</Text>
          <View style={st.kinds}>
            {KINDS.map((k) => (
              <TouchableOpacity key={k.kind} onPress={() => setKind(k.kind)} style={[st.kind, { borderColor: colors.border }, kind === k.kind && { backgroundColor: PRIMARY, borderColor: PRIMARY }]}>
                <Ionicons name={k.icon} size={16} color={kind === k.kind ? "#fff" : PRIMARY} />
                <Text style={{ color: kind === k.kind ? "#fff" : colors.text, fontWeight: "700", fontSize: 13 }}>{k.label}</Text>
              </TouchableOpacity>
            ))}
          </View>
          <TextInput value={message} onChangeText={setMessage} multiline placeholder={hint} placeholderTextColor={colors.textMuted}
            style={[st.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="Your feedback" />
          <TouchableOpacity style={[st.primary, (message.trim().length < 3 || busy) && { opacity: 0.5 }]} disabled={message.trim().length < 3 || busy} onPress={send}>
            <Text style={st.primaryText}>Send</Text>
          </TouchableOpacity>
          <TouchableOpacity onPress={() => askForRating("manual")}><Text style={st.link}>Rate BukkaPay</Text></TouchableOpacity>
        </View>

        {data.length > 0 && <Text style={[st.section, { color: colors.text }]}>What you've sent</Text>}
        {data.map((f) => (
          <View key={f.id} style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <View style={st.row}>
              <Text style={{ color: colors.text, fontWeight: "700", flex: 1, textTransform: "capitalize" }}>
                {f.kind === "rating" ? `${"★".repeat(f.rating ?? 0)} rating` : f.kind === "nps" ? `Recommend: ${f.nps}/10` : f.kind}
              </Text>
              <Text style={{ color: colors.textMuted, fontSize: 12 }}>{format(new Date(f.createdAt), "d MMM")} · {STATUS[f.status] ?? f.status}</Text>
            </View>
            {f.message && <Text style={{ color: colors.text }}>{f.message}</Text>}
            {f.reply && (
              <View style={[st.reply, { borderColor: PRIMARY }]}>
                <Text style={{ color: PRIMARY, fontWeight: "700", fontSize: 12 }}>BukkaPay replied</Text>
                <Text style={{ color: colors.text }}>{f.reply}</Text>
              </View>
            )}
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16, paddingHorizontal: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { color: "#fff", fontSize: 18, fontWeight: "700" },
  body: { padding: 16, gap: 12, paddingBottom: 48 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16, gap: 10 },
  title: { fontSize: 17, fontWeight: "800" },
  kinds: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  kind: { flexDirection: "row", alignItems: "center", gap: 6, borderWidth: 1, borderRadius: 999, paddingVertical: 8, paddingHorizontal: 12 },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, minHeight: 110, textAlignVertical: "top", fontSize: 15 },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#fff", fontSize: 15, fontWeight: "700" },
  link: { color: PRIMARY, fontWeight: "700", textAlign: "center" },
  section: { fontSize: 16, fontWeight: "700", marginTop: 8 },
  row: { flexDirection: "row", alignItems: "center", gap: 8 },
  reply: { borderLeftWidth: 3, paddingLeft: 10, gap: 2 },
});
