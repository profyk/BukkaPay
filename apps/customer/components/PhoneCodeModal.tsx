/**
 * Pop-up that confirms the mobile number already on the account with the 6-digit code we text to it
 * (BulkSMS). It never changes the number: a different number is a contact change (ContactChangeModal),
 * which needs codes to the current and the new contact.
 */
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Modal, Pressable, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { sendPhoneCode, verifyPhoneCode } from "../lib/auth";
import { useTheme } from "../lib/ThemeContext";

type Props = {
  visible: boolean;
  /** The number on the account (E.164). */
  phone?: string | null;
  onVerified: (user: any) => void;
  /** Close without verifying ("I'll do this later" / Cancel). */
  onLater?: () => void;
  laterLabel?: string;
  /** Offer "This isn't my number any more" → open the contact change instead. */
  onChangeNumber?: () => void;
};

export default function PhoneCodeModal({ visible, phone, onVerified, onLater, laterLabel, onChangeNumber }: Props) {
  const { colors } = useTheme();
  const [code, setCode] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [wait, setWait] = useState(0);
  const input = useRef<TextInput>(null);

  const send = async () => {
    setBusy(true); setError(""); setInfo("");
    try {
      const r = await sendPhoneCode();
      setSentTo(r.sentTo);
      setWait(r.resendIn ?? 60);
    } catch (e: any) {
      // Opened again right after a send: the earlier code is still on its way.
      if (e?.status === 429 && /wait/i.test(e.message)) setInfo(e.message);
      else setError(e?.message || "Couldn't send the code. Try again shortly.");
    } finally {
      setBusy(false);
      setTimeout(() => input.current?.focus(), 300);
    }
  };

  useEffect(() => {
    if (!visible) return;
    setCode(""); setError(""); setInfo(""); setSentTo("");
    send();
  }, [visible]);

  useEffect(() => {
    if (!visible || wait <= 0) return;
    const t = setInterval(() => setWait((w) => Math.max(0, w - 1)), 1000);
    return () => clearInterval(t);
  }, [visible, wait > 0]);

  const submit = async (value = code) => {
    if (value.length !== 6 || busy) return;
    setBusy(true); setError("");
    try {
      onVerified(await verifyPhoneCode(value));
    } catch (e: any) {
      setError(e?.message || "That code didn't work. Check it and try again.");
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  const resend = () => {
    if (wait > 0 || busy) return;
    send().then(() => setInfo((i) => i || "A new code is on its way."));
  };

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onLater}>
      <Pressable style={styles.backdrop} onPress={() => {}} />
      <View style={styles.center} pointerEvents="box-none">
        <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={styles.icon}><Ionicons name="phone-portrait-outline" size={28} color="#7C3AED" /></View>
          <Text style={[styles.title, { color: colors.text }]}>Confirm your number</Text>
          <Text style={[styles.sub, { color: colors.textMuted }]}>
            We texted a 6-digit code to <Text style={{ fontWeight: "700", color: colors.text }}>{sentTo || phone}</Text>.
            Once confirmed, people can pay you by this number.
          </Text>
          <TextInput
            ref={input}
            style={[styles.code, { color: colors.text, borderColor: error ? "#DC2626" : colors.border }]}
            value={code}
            onChangeText={(t) => {
              const v = t.replace(/\D/g, "").slice(0, 6);
              setCode(v);
              if (v.length === 6) submit(v);
            }}
            keyboardType="number-pad"
            textContentType="oneTimeCode"
            autoComplete="sms-otp"
            maxLength={6}
            placeholder="••••••"
            placeholderTextColor={colors.textMuted}
            accessibilityLabel="6-digit code"
          />
          {!!error && <Text style={styles.error}>{error}</Text>}
          {!!info && <Text style={[styles.info, { color: colors.textMuted }]}>{info}</Text>}
          <TouchableOpacity style={[styles.primary, (code.length !== 6 || busy) && { opacity: 0.5 }]} disabled={code.length !== 6 || busy} onPress={() => submit()}>
            {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Confirm</Text>}
          </TouchableOpacity>
          <TouchableOpacity onPress={resend} disabled={wait > 0 || busy} accessibilityRole="button">
            <Text style={[styles.link, { color: wait > 0 ? colors.textMuted : "#7C3AED" }]}>
              {wait > 0 ? `Resend code in ${wait}s` : "Resend code"}
            </Text>
          </TouchableOpacity>
          {onChangeNumber && (
            <TouchableOpacity onPress={onChangeNumber} accessibilityRole="button">
              <Text style={[styles.later, { color: colors.textMuted }]}>This isn't my number any more</Text>
            </TouchableOpacity>
          )}
          {onLater && (
            <TouchableOpacity onPress={onLater} accessibilityRole="button">
              <Text style={[styles.later, { color: colors.textMuted }]}>{laterLabel || "I'll do this later"}</Text>
            </TouchableOpacity>
          )}
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { ...StyleSheet.absoluteFillObject, backgroundColor: "rgba(0,0,0,0.5)" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 20 },
  card: { width: "100%", maxWidth: 400, borderRadius: 20, borderWidth: 1, padding: 24, alignItems: "center", gap: 12 },
  icon: { width: 56, height: 56, borderRadius: 28, backgroundColor: "#EDE9FE", alignItems: "center", justifyContent: "center" },
  title: { fontSize: 20, fontWeight: "700" },
  sub: { fontSize: 14, textAlign: "center", lineHeight: 20 },
  code: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 14, fontSize: 26, letterSpacing: 10, textAlign: "center", fontWeight: "700" },
  error: { color: "#DC2626", fontSize: 13, textAlign: "center" },
  info: { fontSize: 13, textAlign: "center" },
  primary: { width: "100%", backgroundColor: "#7C3AED", borderRadius: 12, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#FFFFFF", fontSize: 16, fontWeight: "600" },
  link: { fontSize: 14, fontWeight: "600", paddingVertical: 4 },
  later: { fontSize: 13, paddingVertical: 2 },
});
