/**
 * Change the email on the account: new address + password (or the transaction PIN for Google/Apple
 * accounts without a password), then the 6-digit code we email to the NEW address. The address only
 * changes when that code comes back; the old address gets a notice.
 */
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Modal, Pressable, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { confirmEmailChange, requestEmailChange } from "../lib/auth";
import { useTheme } from "../lib/ThemeContext";

type Props = {
  visible: boolean;
  currentEmail: string;
  /** Google/Apple account without a password: prove it with the transaction PIN instead. */
  usePin?: boolean;
  onChanged: (user: any) => void;
  onClose: () => void;
};

export default function ChangeEmailModal({ visible, currentEmail, usePin, onChanged, onClose }: Props) {
  const { colors } = useTheme();
  const [step, setStep] = useState<"form" | "code">("form");
  const [email, setEmail] = useState("");
  const [secret, setSecret] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [wait, setWait] = useState(0);
  const codeInput = useRef<TextInput>(null);

  useEffect(() => {
    if (!visible) return;
    setStep("form"); setEmail(""); setSecret(""); setCode(""); setError(""); setInfo("");
  }, [visible]);

  useEffect(() => {
    if (!visible || wait <= 0) return;
    const t = setInterval(() => setWait((w) => Math.max(0, w - 1)), 1000);
    return () => clearInterval(t);
  }, [visible, wait > 0]);

  const newEmail = email.trim().toLowerCase();
  const formReady = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(newEmail) && newEmail !== currentEmail.toLowerCase()
    && (usePin ? /^\d{4,6}$/.test(secret) : secret.length > 0);

  const request = async () => {
    if (!formReady || busy) return;
    setBusy(true); setError(""); setInfo("");
    try {
      await requestEmailChange(newEmail, usePin ? { pin: secret } : { password: secret });
      setStep("code"); setCode(""); setWait(60);
      setTimeout(() => codeInput.current?.focus(), 300);
    } catch (e: any) {
      setError(e?.message || "Couldn't send the code. Try again shortly.");
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (value = code) => {
    if (value.length !== 6 || busy) return;
    setBusy(true); setError("");
    try {
      const user = await confirmEmailChange(value);
      onChanged(user);
    } catch (e: any) {
      setError(e?.message || "That code didn't work. Check it and try again.");
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  const resend = async () => {
    if (wait > 0 || busy) return;
    await request();
    setInfo("A new code is on its way.");
  };

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.backdrop} onPress={() => {}} />
      <View style={styles.center} pointerEvents="box-none">
        <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={styles.icon}><Ionicons name="mail-outline" size={28} color="#7C3AED" /></View>
          {step === "form" ? (
            <>
              <Text style={[styles.title, { color: colors.text }]}>Change your email</Text>
              <Text style={[styles.sub, { color: colors.textMuted }]}>
                Now: <Text style={{ fontWeight: "700", color: colors.text }}>{currentEmail}</Text>. We'll email a code to the new address to confirm it.
              </Text>
              <TextInput
                style={[styles.field, { color: colors.text, borderColor: colors.border }]}
                value={email}
                onChangeText={(t) => { setEmail(t); setError(""); }}
                placeholder="New email address"
                placeholderTextColor={colors.textMuted}
                keyboardType="email-address"
                autoCapitalize="none"
                autoCorrect={false}
                autoComplete="email"
                accessibilityLabel="New email address"
              />
              <TextInput
                style={[styles.field, { color: colors.text, borderColor: colors.border }, usePin && { letterSpacing: 6, textAlign: "center" }]}
                value={secret}
                onChangeText={(t) => { setSecret(usePin ? t.replace(/\D/g, "").slice(0, 6) : t); setError(""); }}
                placeholder={usePin ? "Transaction PIN" : "Your password"}
                placeholderTextColor={colors.textMuted}
                keyboardType={usePin ? "number-pad" : "default"}
                secureTextEntry
                autoComplete={usePin ? "off" : "password"}
                accessibilityLabel={usePin ? "Transaction PIN" : "Password"}
              />
              {!!error && <Text style={styles.error}>{error}</Text>}
              <TouchableOpacity style={[styles.primary, (!formReady || busy) && { opacity: 0.5 }]} disabled={!formReady || busy} onPress={request}>
                {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Email me a code</Text>}
              </TouchableOpacity>
            </>
          ) : (
            <>
              <Text style={[styles.title, { color: colors.text }]}>Confirm the new email</Text>
              <Text style={[styles.sub, { color: colors.textMuted }]}>
                We sent a 6-digit code to <Text style={{ fontWeight: "700", color: colors.text }}>{newEmail}</Text>. Enter it below.
              </Text>
              <TextInput
                ref={codeInput}
                style={[styles.code, { color: colors.text, borderColor: error ? "#DC2626" : colors.border }]}
                value={code}
                onChangeText={(t) => {
                  const v = t.replace(/\D/g, "").slice(0, 6);
                  setCode(v);
                  if (v.length === 6) confirm(v);
                }}
                keyboardType="number-pad"
                textContentType="oneTimeCode"
                autoComplete="one-time-code"
                maxLength={6}
                placeholder="••••••"
                placeholderTextColor={colors.textMuted}
                accessibilityLabel="6-digit code"
              />
              {!!error && <Text style={styles.error}>{error}</Text>}
              {!!info && <Text style={[styles.info, { color: colors.textMuted }]}>{info}</Text>}
              <TouchableOpacity style={[styles.primary, (code.length !== 6 || busy) && { opacity: 0.5 }]} disabled={code.length !== 6 || busy} onPress={() => confirm()}>
                {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Confirm</Text>}
              </TouchableOpacity>
              <TouchableOpacity onPress={resend} disabled={wait > 0 || busy} accessibilityRole="button">
                <Text style={[styles.link, { color: wait > 0 ? colors.textMuted : "#7C3AED" }]}>
                  {wait > 0 ? `Resend code in ${wait}s` : "Resend code"}
                </Text>
              </TouchableOpacity>
              <TouchableOpacity onPress={() => { setStep("form"); setError(""); }} accessibilityRole="button">
                <Text style={[styles.later, { color: colors.textMuted }]}>Use a different address</Text>
              </TouchableOpacity>
            </>
          )}
          <TouchableOpacity onPress={onClose} accessibilityRole="button">
            <Text style={[styles.later, { color: colors.textMuted }]}>Cancel</Text>
          </TouchableOpacity>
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
  field: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 13, paddingHorizontal: 14, fontSize: 16 },
  code: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 14, fontSize: 26, letterSpacing: 10, textAlign: "center", fontWeight: "700" },
  error: { color: "#DC2626", fontSize: 13, textAlign: "center" },
  info: { fontSize: 13, textAlign: "center" },
  primary: { width: "100%", backgroundColor: "#7C3AED", borderRadius: 12, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#FFFFFF", fontSize: 16, fontWeight: "600" },
  link: { fontSize: 14, fontWeight: "600", paddingVertical: 4 },
  later: { fontSize: 13, paddingVertical: 2 },
});
