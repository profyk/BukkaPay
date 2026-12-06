import { useState, useEffect } from "react";
import { View, Text, TextInput, TouchableOpacity, ScrollView, ActivityIndicator, StyleSheet, Image, Platform } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useRouter, useLocalSearchParams } from "expo-router";
import * as ImagePicker from "expo-image-picker";
import * as WebBrowser from "expo-web-browser";
import { useQuery } from "@tanstack/react-query";
import { useToast } from "../hooks/use-toast";
import { getCurrentUser, getAuthHeader } from "../lib/auth";
import { fetchKycOptions, getKycStatus, startSmileKyc, submitKyc } from "../lib/api";
import { API_BASE } from "../lib/config";
import { useTheme } from "../lib/ThemeContext";

const DOCUMENT_TYPES: { value: string; label: string; icon: keyof typeof Ionicons.glyphMap }[] = [
  { value: "national_id", label: "National ID", icon: "card-outline" },
  { value: "passport", label: "Passport", icon: "book-outline" },
];

type Shot = { uri: string; base64: string; mime: string };
type Slot = "selfie" | "front" | "back";

/** What to photograph for each document: passports have one photo page; ID cards have two sides. */
function sidesFor(documentType: string): { slot: Slot; label: string; hint: string }[] {
  return documentType === "passport"
    ? [{ slot: "front", label: "Passport photo page", hint: "The page with your photo and the two lines of code at the bottom" }]
    : [{ slot: "front", label: "Front of your ID", hint: "The side with your photo, name and ID number" },
       { slot: "back", label: "Back of your ID", hint: "The other side (barcode / chip side)" }];
}

export default function KycVerification() {
  const router = useRouter();
  const { toast } = useToast();
  const { colors, darkMode } = useTheme();
  const { returnTo } = useLocalSearchParams<{ returnTo?: string }>();

  const [fullName, setFullName] = useState("");
  const [documentType, setDocumentType] = useState("national_id");
  const [documentNumber, setDocumentNumber] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [shots, setShots] = useState<Partial<Record<Slot, Shot>>>({});
  const [consent, setConsent] = useState(false);
  // How this customer verifies: Smile ID (selfie with liveness + document, checked automatically) or photos
  // reviewed by the compliance team. Plus the consent wording the server records (POPIA).
  const { data: options, isLoading: optionsLoading } = useQuery({ queryKey: ["kyc-options"], queryFn: fetchKycOptions });
  const smile = options?.method === "smileid";

  useEffect(() => {
    (async () => {
      const user = await getCurrentUser();
      if (user) setFullName(user.name);
    })();
  }, []);

  const sides = sidesFor(documentType);
  const chooseType = (t: string) => {
    setDocumentType(t);
    setShots((s) => ({ selfie: s.selfie })); // a different document: retake its photos
  };

  /** Photos come from the camera on phones (not the gallery), so they show the real document now.
   *  A browser has no reliable camera API, so there the customer picks the photo. */
  const capture = async (slot: Slot) => {
    const native = Platform.OS !== "web";
    if (native) {
      const { status } = await ImagePicker.requestCameraPermissionsAsync();
      if (status !== "granted") {
        toast({ title: "Camera needed", description: "Allow camera access in your phone's settings to verify your identity." });
        return;
      }
    }
    const opts: ImagePicker.ImagePickerOptions = slot === "selfie"
      ? { cameraType: ImagePicker.CameraType.front, allowsEditing: true, aspect: [1, 1], quality: 0.6, base64: true }
      : { cameraType: ImagePicker.CameraType.back, allowsEditing: false, quality: 0.7, base64: true };
    const result = native ? await ImagePicker.launchCameraAsync(opts)
      : await ImagePicker.launchImageLibraryAsync({ ...opts, mediaTypes: ["images"] });
    const a = !result.canceled ? result.assets[0] : null;
    if (a?.base64) setShots((s) => ({ ...s, [slot]: { uri: a.uri, base64: a.base64!, mime: a.mimeType || "image/jpeg" } }));
  };

  const upload = async (slot: Slot, shot: Shot): Promise<string> => {
    const res = await fetch(`${API_BASE}/api/upload`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
      body: JSON.stringify({ base64: shot.base64, mimeType: shot.mime, filename: `kyc-${slot}.jpg`, purpose: "kyc" }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.url) throw new Error(data.error || "A photo didn't upload. Check your connection and try again.");
    return data.url;
  };

  const missing = [
    !shots.selfie && "a selfie",
    ...sides.filter((d) => !shots[d.slot]).map((d) => d.label.toLowerCase()),
  ].filter(Boolean) as string[];

  const done = (title: string, description: string) => {
    toast({ title, description });
    router.replace((returnTo || "/(tabs)") as any);
  };

  /** Smile ID: open the one-time verification page; Smile captures the selfie (with liveness) and document. */
  const verifyWithSmile = async () => {
    setSubmitting(true);
    try {
      const { url } = await startSmileKyc(fullName.trim(), documentType, documentNumber.trim(), consent);
      if (Platform.OS === "web") {
        window.open(url, "_blank", "noopener");
        toast({ title: "Verification opened in a new tab", description: "Come back here when you've finished." });
        return;
      }
      await WebBrowser.openAuthSessionAsync(url, "bukkapay://kyc-verification");
      const status = await getKycStatus().catch(() => null);
      if (status?.kycStatus === "approved") done("Identity verified", "Your BukkaPay account is fully active.");
      else if (status?.kycStatus === "pending") done("Verification submitted", "We'll let you know as soon as it's checked.");
      else toast({ title: "Not finished", description: "Verification wasn't completed. You can try again." });
    } catch (error: any) {
      toast({ title: "Couldn't start verification", description: error.message, variant: "destructive" });
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async () => {
    if (!fullName.trim() || !documentNumber.trim()) {
      toast({ title: "Almost there", description: "Enter your full legal name and document number.", variant: "destructive" });
      return;
    }
    if (!consent) {
      toast({ title: "Your consent is needed", description: "Tick the box to agree to how we handle your identity information.", variant: "destructive" });
      return;
    }
    if (smile) { await verifyWithSmile(); return; }
    if (missing.length) {
      toast({ title: "Photos needed", description: `Add ${missing.join(" and ")}.`, variant: "destructive" });
      return;
    }
    setSubmitting(true);
    try {
      const photoUrl = await upload("selfie", shots.selfie!);
      const front = await upload("front", shots.front!);
      const back = documentType === "passport" ? null : await upload("back", shots.back!);
      await submitKyc(fullName.trim(), documentType, documentNumber.trim(), photoUrl, front, back, consent);
      done("Verification submitted", "We'll review your details shortly.");
    } catch (error: any) {
      toast({ title: "Couldn't submit", description: error.message, variant: "destructive" });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ScrollView style={[styles.container, { backgroundColor: darkMode ? colors.background : "#F5F3FF" }]} contentContainerStyle={styles.contentContainer} keyboardShouldPersistTaps="handled">
      <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
        <View style={[styles.iconWrap, { backgroundColor: colors.primaryLight }]}>
          <Ionicons name="shield-checkmark" size={32} color={colors.primary} />
        </View>

        <Text style={[styles.title, { color: colors.text }]}>Verify Your Identity</Text>
        <Text style={[styles.subtitle, { color: colors.textMuted }]}>
          BukkaPay requires identity verification (KYC) to protect your account and comply with financial
          regulations. This only takes a minute.
        </Text>

        <View style={styles.form}>
          {!smile && !optionsLoading && (<View style={styles.fieldGroup}>
            <Text style={[styles.label, { color: colors.text }]}>Verification Selfie</Text>
            <TouchableOpacity style={[styles.selfieBox, { borderColor: colors.border, backgroundColor: colors.inputBg }]} onPress={() => capture("selfie")}
              accessibilityRole="button" accessibilityLabel={shots.selfie ? "Retake selfie" : "Take a selfie"}>
              {shots.selfie ? (
                <Image source={{ uri: shots.selfie.uri }} style={styles.selfiePreview} />
              ) : (
                <View style={{ alignItems: "center", gap: 6 }}>
                  <Ionicons name="camera" size={26} color={colors.primary} />
                  <Text style={[styles.selfieHint, { color: colors.textMuted }]}>Tap to take a selfie</Text>
                </View>
              )}
              {shots.selfie && (
                <View style={[styles.selfieEditBadge, { backgroundColor: colors.primary }]}>
                  <Ionicons name="pencil" size={12} color="#fff" />
                </View>
              )}
            </TouchableOpacity>
            <Text style={[styles.selfieSub, { color: colors.textMuted }]}>
              Face the camera in good light, no hat or sunglasses. We compare it with your document photo.
              It is kept only as verification evidence, never shown as your profile picture.
            </Text>
          </View>)}

          <View style={styles.fieldGroup}>
            <Text style={[styles.label, { color: colors.text }]}>Full Legal Name</Text>
            <View style={[styles.inputContainer, { borderColor: colors.border, backgroundColor: colors.inputBg }]}>
              <Ionicons name="person-outline" size={20} color={colors.textMuted} style={styles.inputIcon} />
              <TextInput
                style={[styles.input, { color: colors.text }]}
                value={fullName}
                onChangeText={setFullName}
                placeholder="As it appears on your ID"
                placeholderTextColor={colors.textMuted}
              />
            </View>
          </View>

          <View style={styles.fieldGroup}>
            <Text style={[styles.label, { color: colors.text }]}>Document Type</Text>
            <View style={styles.docTypeRow}>
              {DOCUMENT_TYPES.map((d) => (
                <TouchableOpacity
                  key={d.value}
                  style={[
                    styles.docTypeOption,
                    { borderColor: colors.border, backgroundColor: colors.surface },
                    documentType === d.value && { borderColor: colors.primary, backgroundColor: colors.primaryLight },
                  ]}
                  onPress={() => chooseType(d.value)}
                >
                  <Ionicons name={d.icon} size={20} color={documentType === d.value ? colors.primary : colors.textMuted} />
                  <Text style={[styles.docTypeLabel, { color: colors.textMuted }, documentType === d.value && { color: colors.primary }]}>
                    {d.label}
                  </Text>
                </TouchableOpacity>
              ))}
            </View>
          </View>

          {!smile && !optionsLoading && (<View style={styles.fieldGroup}>
            <Text style={[styles.label, { color: colors.text }]}>Photos of your document</Text>
            <View style={[styles.tips, { backgroundColor: colors.inputBg, borderColor: colors.border }]}>
              {["Use the original document, not a copy or a screen",
                "Lay it flat in good light, with no glare or shadow",
                "All four corners in the photo, every detail readable",
                "Not expired"].map((t) => (
                <View key={t} style={styles.tipRow}>
                  <Ionicons name="checkmark-circle" size={14} color="#10B981" />
                  <Text style={[styles.tipText, { color: colors.textMuted }]}>{t}</Text>
                </View>
              ))}
            </View>
            <View style={styles.docShots}>
              {sides.map((d) => {
                const shot = shots[d.slot];
                return (
                  <TouchableOpacity key={d.slot} onPress={() => capture(d.slot)} accessibilityRole="button"
                    accessibilityLabel={shot ? `Retake ${d.label}` : `Take a photo: ${d.label}`}
                    style={[styles.docShot, { borderColor: shot ? colors.primary : colors.border, backgroundColor: colors.inputBg }]}>
                    {shot ? (
                      <Image source={{ uri: shot.uri }} style={styles.docShotImage} resizeMode="cover" />
                    ) : (
                      <View style={{ alignItems: "center", gap: 4, paddingHorizontal: 8 }}>
                        <Ionicons name="camera-outline" size={24} color={colors.primary} />
                        <Text style={[styles.docShotLabel, { color: colors.text }]}>{d.label}</Text>
                        <Text style={[styles.docShotHint, { color: colors.textMuted }]}>{d.hint}</Text>
                      </View>
                    )}
                    {shot && (
                      <View style={[styles.docShotBadge, { backgroundColor: colors.primary }]}>
                        <Text style={styles.docShotBadgeText}>{d.label} · tap to retake</Text>
                      </View>
                    )}
                  </TouchableOpacity>
                );
              })}
            </View>
          </View>)}

          <View style={styles.fieldGroup}>
            <Text style={[styles.label, { color: colors.text }]}>Document Number</Text>
            <View style={[styles.inputContainer, { borderColor: colors.border, backgroundColor: colors.inputBg }]}>
              <Ionicons name="document-text-outline" size={20} color={colors.textMuted} style={styles.inputIcon} />
              <TextInput
                style={[styles.input, { color: colors.text }]}
                value={documentNumber}
                onChangeText={setDocumentNumber}
                placeholder="Enter the document number"
                placeholderTextColor={colors.textMuted}
                autoCapitalize="characters"
              />
            </View>
          </View>

          {smile && (
            <View style={[styles.tips, { backgroundColor: colors.inputBg, borderColor: colors.border }]}>
              <View style={styles.tipRow}>
                <Ionicons name="scan-outline" size={16} color={colors.primary} />
                <Text style={[styles.tipText, { color: colors.text, fontWeight: "700" }]}>Next: a quick face scan and your document</Text>
              </View>
              <Text style={[styles.tipText, { color: colors.textMuted }]}>
                Our verification partner Smile ID opens a secure page: you'll take a short selfie video and photograph
                your {documentType === "passport" ? "passport photo page" : "ID (front and back)"}. Have it with you, in good light.
              </Text>
            </View>
          )}

          {options?.consent && (
            <TouchableOpacity onPress={() => setConsent((c) => !c)} style={styles.consentRow} accessibilityRole="checkbox"
              accessibilityState={{ checked: consent }} accessibilityLabel="I agree to how BukkaPay handles my identity information">
              <Ionicons name={consent ? "checkbox" : "square-outline"} size={22} color={consent ? colors.primary : colors.textMuted} />
              <Text style={[styles.consentText, { color: colors.textMuted }]}>{options.consent.text}</Text>
            </TouchableOpacity>
          )}

          <TouchableOpacity
            style={[styles.submitButton, (submitting || !consent) && styles.disabledButton]}
            onPress={handleSubmit}
            disabled={submitting || optionsLoading}
          >
            {submitting ? (
              <ActivityIndicator color="#FFFFFF" />
            ) : (
              <Text style={styles.submitButtonText}>{smile ? "Continue to verification" : "Submit for Verification"}</Text>
            )}
          </TouchableOpacity>
        </View>

        <View style={[styles.securityRow, { borderTopColor: colors.border }]}>
          <Ionicons name="lock-closed" size={14} color="#10B981" />
          <Text style={[styles.securityText, { color: colors.textMuted }]}>Stored privately, opened only by our verification team (every access is logged), kept as the law requires, then destroyed</Text>
        </View>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: "#F5F3FF" },
  contentContainer: { flexGrow: 1, justifyContent: "center", padding: 16 },
  card: {
    backgroundColor: "#FFFFFF", borderRadius: 24, padding: 32,
    borderWidth: 1, borderColor: "#E5E7EB",
    shadowColor: "#000", shadowOffset: { width: 0, height: 4 }, shadowOpacity: 0.1, shadowRadius: 12, elevation: 8,
  },
  iconWrap: {
    alignSelf: "center", width: 64, height: 64, borderRadius: 20,
    backgroundColor: "#F4F3FF", alignItems: "center", justifyContent: "center", marginBottom: 20,
  },
  title: { fontSize: 24, fontWeight: "700", textAlign: "center", color: "#1A1A2E", marginBottom: 8 },
  subtitle: { textAlign: "center", color: "#6B7280", fontSize: 13, lineHeight: 20, marginBottom: 28 },
  form: { gap: 12 },
  fieldGroup: { marginBottom: 4 },
  selfieBox: {
    alignSelf: "center", width: 120, height: 120, borderRadius: 60,
    borderWidth: 2, borderStyle: "dashed", alignItems: "center", justifyContent: "center",
    overflow: "hidden", position: "relative",
  },
  selfiePreview: { width: "100%", height: "100%" },
  selfieHint: { fontSize: 11, fontWeight: "600", textAlign: "center", paddingHorizontal: 8 },
  selfieEditBadge: {
    position: "absolute", bottom: 4, right: 4, borderRadius: 10, padding: 4,
  },
  selfieSub: { fontSize: 11, textAlign: "center", marginTop: 8 },
  label: { fontSize: 14, fontWeight: "500", color: "#1A1A2E", marginBottom: 8 },
  inputContainer: {
    flexDirection: "row", alignItems: "center",
    borderWidth: 1, borderColor: "#E5E7EB", borderRadius: 12, backgroundColor: "#FFFFFF",
  },
  inputIcon: { paddingLeft: 12 },
  input: { flex: 1, paddingVertical: 14, paddingHorizontal: 10, fontSize: 16, color: "#1A1A2E" },
  docTypeRow: { flexDirection: "row", gap: 8 },
  docTypeOption: {
    flex: 1, alignItems: "center", gap: 6, paddingVertical: 14, borderRadius: 12,
    borderWidth: 1.5, borderColor: "#E5E7EB", backgroundColor: "#FAFAFE",
  },
  docTypeOptionActive: { borderColor: "#7C3AED", backgroundColor: "#F4F3FF" },
  docTypeLabel: { fontSize: 11, fontWeight: "600", color: "#6B7280", textAlign: "center" },
  docTypeLabelActive: { color: "#7C3AED" },
  tips: { borderWidth: 1, borderRadius: 12, padding: 10, gap: 4, marginBottom: 10 },
  tipRow: { flexDirection: "row", alignItems: "center", gap: 6 },
  tipText: { fontSize: 12, flexShrink: 1 },
  docShots: { gap: 10 },
  consentRow: { flexDirection: "row", gap: 10, alignItems: "flex-start", paddingVertical: 4 },
  consentText: { flex: 1, fontSize: 12, lineHeight: 17 },
  docShot: { height: 150, borderRadius: 14, borderWidth: 2, borderStyle: "dashed", alignItems: "center",
             justifyContent: "center", overflow: "hidden" },
  docShotImage: { width: "100%", height: "100%" },
  docShotLabel: { fontSize: 13, fontWeight: "700" },
  docShotHint: { fontSize: 11, textAlign: "center" },
  docShotBadge: { position: "absolute", bottom: 8, left: 8, borderRadius: 8, paddingHorizontal: 8, paddingVertical: 3 },
  docShotBadgeText: { color: "#FFFFFF", fontSize: 11, fontWeight: "700" },
  submitButton: { backgroundColor: "#7C3AED", borderRadius: 12, paddingVertical: 16, alignItems: "center", marginTop: 8 },
  disabledButton: { opacity: 0.6 },
  submitButtonText: { color: "#FFFFFF", fontSize: 18, fontWeight: "600" },
  securityRow: {
    flexDirection: "row", alignItems: "center", gap: 8, justifyContent: "center",
    marginTop: 24, paddingTop: 20, borderTopWidth: 1, borderTopColor: "#E5E7EB",
  },
  securityText: { fontSize: 12, color: "#6B7280", flexShrink: 1, textAlign: "center" },
});
