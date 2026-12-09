/** "How are we doing?" — shown rarely, after a success. 4–5 stars → invite a store review; 1–3 → ask what went wrong
 *  (goes straight to the team, who can reply in the app). Also asks the 0–10 recommend question. */
import { useEffect, useState } from "react";
import { Linking, Modal, Platform, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { dismissPrompt, onRatingRequest, sendFeedback, shouldPrompt, STORE_URL, type Trigger } from "../lib/feedback";
import { useTheme } from "../lib/ThemeContext";

const PRIMARY = "#7C3AED";

export default function RatePrompt() {
  const { colors } = useTheme();
  const [trigger, setTrigger] = useState<Trigger | null>(null);
  const [stars, setStars] = useState(0);
  const [nps, setNps] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const [step, setStep] = useState<"rate" | "tell" | "thanks">("rate");
  const [storeReview, setStoreReview] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => onRatingRequest(async (t) => {
    try { if ((await shouldPrompt(t)).prompt) { setStars(0); setNps(null); setMessage(""); setStep("rate"); setTrigger(t); } } catch { /* never interrupt */ }
  }), []);

  const close = (dismissed = false) => { if (dismissed) dismissPrompt().catch(() => {}); setTrigger(null); };
  const submit = async () => {
    setBusy(true);
    try {
      const r = await sendFeedback({ rating: stars, nps: nps ?? undefined, message: message.trim() || undefined, context: { trigger: trigger ?? "" } });
      setStoreReview(!!r.storeReview && !!STORE_URL && Platform.OS === "android");
      setStep("thanks");
    } catch { setStep("thanks"); } finally { setBusy(false); }
  };
  const next = () => (stars <= 3 ? setStep("tell") : submit());

  if (!trigger) return null;
  return (
    <Modal transparent animationType="fade" visible onRequestClose={() => close(true)}>
      <View style={st.backdrop}>
        <View style={[st.card, { backgroundColor: colors.card }]}>
          <TouchableOpacity style={st.x} onPress={() => close(step !== "thanks")} accessibilityLabel="Not now"><Ionicons name="close" size={22} color={colors.textMuted} /></TouchableOpacity>
          {step === "rate" && (<>
            <Text style={[st.title, { color: colors.text }]}>How is BukkaPay working for you?</Text>
            <View style={st.stars}>
              {[1, 2, 3, 4, 5].map((n) => (
                <TouchableOpacity key={n} onPress={() => setStars(n)} accessibilityLabel={`${n} star${n > 1 ? "s" : ""}`}>
                  <Ionicons name={n <= stars ? "star" : "star-outline"} size={38} color="#F59E0B" />
                </TouchableOpacity>
              ))}
            </View>
            {stars > 0 && (<>
              <Text style={{ color: colors.textMuted, textAlign: "center", marginTop: 6 }}>How likely are you to recommend us to a friend?</Text>
              <View style={st.nps}>
                {Array.from({ length: 11 }, (_, i) => (
                  <TouchableOpacity key={i} onPress={() => setNps(i)} style={[st.npsBtn, { borderColor: colors.border }, nps === i && { backgroundColor: PRIMARY, borderColor: PRIMARY }]} accessibilityLabel={`${i} out of 10`}>
                    <Text style={{ color: nps === i ? "#fff" : colors.text, fontSize: 12, fontWeight: "700" }}>{i}</Text>
                  </TouchableOpacity>
                ))}
              </View>
              <TouchableOpacity style={[st.primary, busy && { opacity: 0.6 }]} disabled={busy} onPress={next}><Text style={st.primaryText}>{stars <= 3 ? "Next" : "Send"}</Text></TouchableOpacity>
            </>)}
            <TouchableOpacity onPress={() => close(true)}><Text style={[st.link, { color: colors.textMuted }]}>Not now</Text></TouchableOpacity>
          </>)}
          {step === "tell" && (<>
            <Text style={[st.title, { color: colors.text }]}>Sorry about that — what went wrong?</Text>
            <TextInput value={message} onChangeText={setMessage} multiline placeholder="Tell us what to fix. The BukkaPay team reads every message."
              placeholderTextColor={colors.textMuted} style={[st.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="What went wrong" />
            <TouchableOpacity style={[st.primary, busy && { opacity: 0.6 }]} disabled={busy} onPress={submit}><Text style={st.primaryText}>Send to the team</Text></TouchableOpacity>
          </>)}
          {step === "thanks" && (<>
            <Ionicons name="heart" size={44} color={PRIMARY} style={{ alignSelf: "center" }} />
            <Text style={[st.title, { color: colors.text }]}>Thank you!</Text>
            <Text style={{ color: colors.textMuted, textAlign: "center" }}>{stars <= 3 ? "We'll look into it, and we may reply in the app." : "It means a lot to a young African fintech."}</Text>
            {storeReview && (
              <TouchableOpacity style={st.primary} onPress={() => { Linking.openURL(STORE_URL!).catch(() => {}); close(); }}>
                <Text style={st.primaryText}>Rate us on Google Play</Text>
              </TouchableOpacity>
            )}
            <TouchableOpacity onPress={() => close()}><Text style={[st.link, { color: colors.textMuted }]}>Close</Text></TouchableOpacity>
          </>)}
        </View>
      </View>
    </Modal>
  );
}

const st = StyleSheet.create({
  backdrop: { flex: 1, backgroundColor: "rgba(0,0,0,0.45)", justifyContent: "flex-end" },
  card: { borderTopLeftRadius: 24, borderTopRightRadius: 24, padding: 22, paddingBottom: 36, gap: 12 },
  x: { position: "absolute", right: 14, top: 14, zIndex: 1 },
  title: { fontSize: 18, fontWeight: "800", textAlign: "center", marginTop: 8 },
  stars: { flexDirection: "row", justifyContent: "center", gap: 8 },
  nps: { flexDirection: "row", flexWrap: "wrap", justifyContent: "center", gap: 6 },
  npsBtn: { width: 30, height: 30, borderRadius: 15, borderWidth: 1, alignItems: "center", justifyContent: "center" },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, minHeight: 100, textAlignVertical: "top", fontSize: 15 },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#fff", fontSize: 15, fontWeight: "700" },
  link: { textAlign: "center", fontWeight: "600" },
});
