/**
 * Pop-up that confirms a mobile number with the 6-digit code we text to it (BulkSMS).
 *
 * - `phone` given and `allowChange` false: texts the number on the account and asks for the code.
 * - `allowChange`: first asks which number (pre-filled), then texts that one. Replacing a number that
 *   is already verified needs the transaction PIN (`needsPin`).
 * Until the code is typed back nothing changes on the account.
 */
import { useEffect, useRef, useState } from "react";
import { ActivityIndicator, Modal, Pressable, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { sendPhoneCode, verifyPhoneCode } from "../lib/auth";
import { useTheme } from "../lib/ThemeContext";

type Props = {
  visible: boolean;
  /** The number on the account (E.164), if any. */
  phone?: string | null;
  /** Let the customer type a different number first. */
  allowChange?: boolean;
  /** Replacing a verified number: ask for the transaction PIN. */
  needsPin?: boolean;
  onVerified: (user: any) => void;
  /** Close without verifying ("I'll do this later" / Cancel). */
  onLater?: () => void;
  laterLabel?: string;
};

export default function PhoneCodeModal({ visible, phone, allowChange, needsPin, onVerified, onLater, laterLabel }: Props) {
  const { colors } = useTheme();
  const [step, setStep] = useState<"number" | "code">("number");
  const [number, setNumber] = useState("");
  const [pin, setPin] = useState("");
  const [code, setCode] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [wait, setWait] = useState(0);
  const codeInput = useRef<TextInput>(null);

  const send = async (target?: string) => {
    setBusy(true); setError(""); setInfo("");
    try {
      const r = await sendPhoneCode(target, target ? pin : undefined);
      setSentTo(r.sentTo);
      setStep("code");
      setCode("");
      setWait(r.resendIn ?? 60);
      setTimeout(() => codeInput.current?.focus(), 300);
    } catch (e: any) {
      // Opening again right after a send: the earlier code is still on its way.
      if (e?.status === 429 && /wait/i.test(e.message) && !target) {
        setStep("code"); setInfo(e.message);
      } else {
        setError(e?.message || "Couldn't send the code. Try again shortly.");
      }
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!visible) return;
    setCode(""); setPin(""); setError(""); setInfo(""); setSentTo("");
    setNumber(phone || "");
    if (allowChange || !phone) {
      setStep("number");
    } else {
      setStep("code");
      send();
    }
  }, [visible]);

  useEffect(() => {
    if (!visible || wait <= 0) return;
    const t = setInterval(() => setWait((w) => Math.max(0, w - 1)), 1000);
    return () => clearInterval(t);
  }, [visible, wait > 0]);

  const changingNumber = () => {
    const typed = number.trim();
    return !!typed && typed.replace(/\D/g, "") !== (phone || "").replace(/\D/g, "");
  };

  const submitNumber = () => {
    if (!number.trim() || busy) return;
    if (changingNumber()) {
      if (needsPin && !/^\d{4,6}$/.test(pin)) { setError("Enter your transaction PIN"); return; }
      send(number.trim());
    } else {
      send();
    }
  };

  const submitCode = async (value = code) => {
    if (value.length !== 6 || busy) return;
    setBusy(true); setError("");
    try {
      const user = await verifyPhoneCode(value);
      onVerified(user);
    } catch (e: any) {
      setError(e?.message || "That code didn't work. Check it and try again.");
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  const resend = () => {
    if (wait > 0 || busy) return;
    send(changingNumber() ? number.trim() : undefined).then(() => setInfo("A new code is on its way."));
  };

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onLater}>
      <Pressable style={styles.backdrop} onPress={() => {}} />
      <View style={styles.center} pointerEvents="box-none">
        <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <View style={styles.icon}><Ionicons name="phone-portrait-outline" size={28} color="#7C3AED" /></View>

          {step === "number" ? (
            <>
              <Text style={[styles.title, { color: colors.text }]}>{phone ? "Your mobile number" : "Add your mobile number"}</Text>
              <Text style={[styles.sub, { color: colors.textMuted }]}>
                We'll text a 6-digit code to confirm it's yours. Once confirmed, people can pay you by this number.
              </Text>
              <TextInput
                style={[styles.field, { color: colors.text, borderColor: colors.border }]}
                value={number}
                onChangeText={(t) => { setNumber(t); setError(""); }}
                placeholder="082 123 4567 or +27 82 123 4567"
                placeholderTextColor={colors.textMuted}
                keyboardType="phone-pad"
                autoComplete="tel"
                textContentType="telephoneNumber"
                accessibilityLabel="Mobile number"
              />
              {needsPin && changingNumber() && (
                <TextInput
                  style={[styles.field, { color: colors.text, borderColor: colors.border, letterSpacing: 6, textAlign: "center" }]}
                  value={pin}
                  onChangeText={(t) => setPin(t.replace(/\D/g, "").slice(0, 6))}
                  placeholder="Transaction PIN"
                  placeholderTextColor={colors.textMuted}
                  keyboardType="number-pad"
                  secureTextEntry
                  accessibilityLabel="Transaction PIN"
                />
              )}
              {!!error && <Text style={styles.error}>{error}</Text>}
              <TouchableOpacity style={[styles.primary, (!number.trim() || busy) && { opacity: 0.5 }]} disabled={!number.trim() || busy} onPress={submitNumber}>
                {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Text me a code</Text>}
              </TouchableOpacity>
            </>
          ) : (
            <>
              <Text style={[styles.title, { color: colors.text }]}>Confirm your number</Text>
              <Text style={[styles.sub, { color: colors.textMuted }]}>
                {sentTo
                  ? <>We texted a 6-digit code to <Text style={{ fontWeight: "700", color: colors.text }}>{sentTo}</Text>. Enter it below.</>
                  : "Enter the 6-digit code we texted you."}
              </Text>
              <TextInput
                ref={codeInput}
                style={[styles.code, { color: colors.text, borderColor: error ? "#DC2626" : colors.border }]}
                value={code}
                onChangeText={(t) => {
                  const v = t.replace(/\D/g, "").slice(0, 6);
                  setCode(v);
                  if (v.length === 6) submitCode(v);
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
              <TouchableOpacity style={[styles.primary, (code.length !== 6 || busy) && { opacity: 0.5 }]} disabled={code.length !== 6 || busy} onPress={() => submitCode()}>
                {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Confirm</Text>}
              </TouchableOpacity>
              <TouchableOpacity onPress={resend} disabled={wait > 0 || busy} accessibilityRole="button">
                <Text style={[styles.link, { color: wait > 0 ? colors.textMuted : "#7C3AED" }]}>
                  {wait > 0 ? `Resend code in ${wait}s` : "Resend code"}
                </Text>
              </TouchableOpacity>
              {(allowChange || !phone) && (
                <TouchableOpacity onPress={() => { setStep("number"); setError(""); setInfo(""); }} accessibilityRole="button">
                  <Text style={[styles.later, { color: colors.textMuted }]}>Use a different number</Text>
                </TouchableOpacity>
              )}
            </>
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
  field: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 13, paddingHorizontal: 14, fontSize: 16 },
  code: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 14, fontSize: 26, letterSpacing: 10, textAlign: "center", fontWeight: "700" },
  error: { color: "#DC2626", fontSize: 13, textAlign: "center" },
  info: { fontSize: 13, textAlign: "center" },
  primary: { width: "100%", backgroundColor: "#7C3AED", borderRadius: 12, paddingVertical: 15, alignItems: "center" },
  primaryText: { color: "#FFFFFF", fontSize: 16, fontWeight: "600" },
  link: { fontSize: 14, fontWeight: "600", paddingVertical: 4 },
  later: { fontSize: 13, paddingVertical: 2 },
});
