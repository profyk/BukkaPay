/**
 * Change the email address or mobile number on the account — the only way it can change.
 *
 * Step 1: the customer types the CURRENT value and the new one. The server checks the current one matches,
 *         then sends a code to the current contact (or, if that was never confirmed, to the account's other
 *         confirmed contact) and a code to the new contact.
 * Step 2: both codes + password (or transaction PIN for Google/Apple accounts). Only then does it change;
 *         other devices are signed out and the old contact is told.
 * A request support opened for the customer (`pending`) starts at step 2.
 */
import { useEffect, useState } from "react";
import { ActivityIndicator, Modal, Pressable, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import {
  cancelContactChange, completeContactChange, resendContactChangeCode, startContactChange,
  type ContactChange, type ContactKind,
} from "../lib/auth";
import { useTheme } from "../lib/ThemeContext";

type Props = {
  visible: boolean;
  kind: ContactKind;
  /** The account has no value yet (e.g. no mobile number): there is no current value to type. */
  hasCurrent: boolean;
  /** Google/Apple account without a password: confirm with the transaction PIN. */
  usePin?: boolean;
  /** An open request to finish (e.g. opened by support). */
  pending?: ContactChange | null;
  onChanged: (user: any) => void;
  onClose: () => void;
};

const WAIT = 60;

export default function ContactChangeModal({ visible, kind, hasCurrent, usePin, pending, onChanged, onClose }: Props) {
  const { colors } = useTheme();
  const label = kind === "email" ? "email address" : "mobile number";
  const [req, setReq] = useState<ContactChange | null>(null);
  const [oldValue, setOldValue] = useState("");
  const [newValue, setNewValue] = useState("");
  const [oldCode, setOldCode] = useState("");
  const [newCode, setNewCode] = useState("");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [wait, setWait] = useState({ old: 0, new: 0 });

  useEffect(() => {
    if (!visible) return;
    setReq(pending && pending.kind === kind ? pending : null);
    setOldValue(""); setNewValue(""); setOldCode(""); setNewCode(""); setSecret(""); setError(""); setInfo("");
    setWait({ old: pending ? 0 : WAIT, new: pending ? 0 : WAIT });
  }, [visible]);

  useEffect(() => {
    if (!visible || (wait.old <= 0 && wait.new <= 0)) return;
    const t = setInterval(() => setWait((w) => ({ old: Math.max(0, w.old - 1), new: Math.max(0, w.new - 1) })), 1000);
    return () => clearInterval(t);
  }, [visible, wait.old > 0 || wait.new > 0]);

  const kb = kind === "email" ? "email-address" : "phone-pad";
  const startReady = newValue.trim().length > 3 && (!hasCurrent || oldValue.trim().length > 3);
  const finishReady = oldCode.length === 6 && newCode.length === 6 && (usePin ? /^\d{4,6}$/.test(secret) : secret.length > 0);

  const start = async () => {
    if (!startReady || busy) return;
    setBusy(true); setError("");
    try {
      setReq(await startContactChange(kind, hasCurrent ? oldValue.trim() : "", newValue.trim()));
      setWait({ old: WAIT, new: WAIT });
    } catch (e: any) {
      setError(e?.message || "Couldn't start the change. Try again shortly.");
    } finally {
      setBusy(false);
    }
  };

  const finish = async () => {
    if (!req || !finishReady || busy) return;
    setBusy(true); setError("");
    try {
      const user = await completeContactChange(req.id, { oldCode, newCode }, usePin ? { pin: secret } : { password: secret });
      onChanged(user);
    } catch (e: any) {
      setError(e?.message || "That didn't work. Check the codes and try again.");
      if (/closed|expired|start a new one/i.test(e?.message || "")) setReq(null);
    } finally {
      setBusy(false);
    }
  };

  const resend = async (side: "old" | "new") => {
    if (!req || wait[side] > 0) return;
    setError(""); setInfo("");
    try {
      const r = await resendContactChangeCode(req.id, side);
      setInfo(`A new code is on its way to ${r.sentTo}.`);
      setWait((w) => ({ ...w, [side]: WAIT }));
    } catch (e: any) {
      setError(e?.message || "Couldn't send a new code.");
    }
  };

  const cancel = async () => {
    if (req) await cancelContactChange(req.id).catch(() => {});
    onClose();
  };

  const field = (value: string, set: (v: string) => void, placeholder: string, extra: object = {}) => (
    <TextInput style={[styles.field, { color: colors.text, borderColor: colors.border }]} value={value}
      onChangeText={(t) => { set(t); setError(""); }} placeholder={placeholder} placeholderTextColor={colors.textMuted}
      autoCapitalize="none" autoCorrect={false} {...extra} />
  );
  const codeField = (value: string, set: (v: string) => void, a11y: string) => (
    <TextInput style={[styles.code, { color: colors.text, borderColor: colors.border }]} value={value}
      onChangeText={(t) => { set(t.replace(/\D/g, "").slice(0, 6)); setError(""); }}
      keyboardType="number-pad" maxLength={6} placeholder="••••••" placeholderTextColor={colors.textMuted}
      accessibilityLabel={a11y} />
  );

  return (
    <Modal visible={visible} transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.backdrop} onPress={() => {}} />
      <View style={styles.center} pointerEvents="box-none">
        <ScrollView style={{ width: "100%", maxWidth: 420 }} contentContainerStyle={{ flexGrow: 1, justifyContent: "center" }} keyboardShouldPersistTaps="handled">
          <View style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <View style={styles.icon}><Ionicons name={kind === "email" ? "mail-outline" : "phone-portrait-outline"} size={28} color="#7C3AED" /></View>

            {!req ? (
              <>
                <Text style={[styles.title, { color: colors.text }]}>{hasCurrent ? `Change your ${label}` : `Add your ${label}`}</Text>
                <Text style={[styles.sub, { color: colors.textMuted }]}>
                  For your security we send a code to your current contact and to the new one. Nothing changes until you enter both.
                </Text>
                {hasCurrent && (
                  <>
                    <Text style={[styles.label, { color: colors.text }]}>Current {label}</Text>
                    {field(oldValue, setOldValue, kind === "email" ? "The email on your account now" : "The number on your account now",
                      { keyboardType: kb, accessibilityLabel: `Current ${label}` })}
                  </>
                )}
                <Text style={[styles.label, { color: colors.text }]}>New {label}</Text>
                {field(newValue, setNewValue, kind === "email" ? "name@example.com" : "082 123 4567 or +27 82 123 4567",
                  { keyboardType: kb, accessibilityLabel: `New ${label}` })}
                {!!error && <Text style={styles.error}>{error}</Text>}
                <TouchableOpacity style={[styles.primary, (!startReady || busy) && { opacity: 0.5 }]} disabled={!startReady || busy} onPress={start}>
                  {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Send the codes</Text>}
                </TouchableOpacity>
              </>
            ) : (
              <>
                <Text style={[styles.title, { color: colors.text }]}>Enter both codes</Text>
                {req.initiatedBy === "admin" && (
                  <Text style={[styles.notice, { color: colors.text }]}>
                    BukkaPay support started this change for you. If you didn't ask for it, tap Cancel request.
                  </Text>
                )}
                <Text style={[styles.sub, { color: colors.textMuted }]}>
                  Changing your {label} to <Text style={{ fontWeight: "700", color: colors.text }}>{req.newValue}</Text>.
                </Text>

                <Text style={[styles.label, { color: colors.text }]}>Code sent to {req.oldDestination} {req.oldChannel === kind ? "(current)" : `(your ${req.oldChannel === "email" ? "email" : "number"})`}</Text>
                {codeField(oldCode, setOldCode, "Code sent to your current contact")}
                <TouchableOpacity onPress={() => resend("old")} disabled={wait.old > 0}>
                  <Text style={[styles.link, { color: wait.old > 0 ? colors.textMuted : "#7C3AED" }]}>{wait.old > 0 ? `Resend in ${wait.old}s` : "Resend this code"}</Text>
                </TouchableOpacity>

                <Text style={[styles.label, { color: colors.text }]}>Code sent to {req.newDestination} (new)</Text>
                {codeField(newCode, setNewCode, "Code sent to your new contact")}
                <TouchableOpacity onPress={() => resend("new")} disabled={wait.new > 0}>
                  <Text style={[styles.link, { color: wait.new > 0 ? colors.textMuted : "#7C3AED" }]}>{wait.new > 0 ? `Resend in ${wait.new}s` : "Resend this code"}</Text>
                </TouchableOpacity>

                <Text style={[styles.label, { color: colors.text }]}>{usePin ? "Transaction PIN" : "Your password"}</Text>
                <TextInput style={[styles.field, { color: colors.text, borderColor: colors.border }, usePin && { letterSpacing: 6, textAlign: "center" }]}
                  value={secret} onChangeText={(t) => { setSecret(usePin ? t.replace(/\D/g, "").slice(0, 6) : t); setError(""); }}
                  secureTextEntry keyboardType={usePin ? "number-pad" : "default"} placeholder={usePin ? "PIN" : "Password"}
                  placeholderTextColor={colors.textMuted} accessibilityLabel={usePin ? "Transaction PIN" : "Password"} />

                {!!error && <Text style={styles.error}>{error}</Text>}
                {!!info && <Text style={[styles.info, { color: colors.textMuted }]}>{info}</Text>}
                <TouchableOpacity style={[styles.primary, (!finishReady || busy) && { opacity: 0.5 }]} disabled={!finishReady || busy} onPress={finish}>
                  {busy ? <ActivityIndicator color="#FFFFFF" /> : <Text style={styles.primaryText}>Confirm change</Text>}
                </TouchableOpacity>
                <Text style={[styles.small, { color: colors.textMuted }]}>Other devices signed in to your account will be signed out.</Text>
                <TouchableOpacity onPress={cancel} accessibilityRole="button">
                  <Text style={[styles.later, { color: "#DC2626" }]}>Cancel request</Text>
                </TouchableOpacity>
              </>
            )}
            <TouchableOpacity onPress={onClose} accessibilityRole="button">
              <Text style={[styles.later, { color: colors.textMuted }]}>{req ? "Finish later" : "Cancel"}</Text>
            </TouchableOpacity>
          </View>
        </ScrollView>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { ...StyleSheet.absoluteFillObject, backgroundColor: "rgba(0,0,0,0.5)" },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: 20 },
  card: { width: "100%", borderRadius: 20, borderWidth: 1, padding: 22, alignItems: "stretch", gap: 10 },
  icon: { alignSelf: "center", width: 56, height: 56, borderRadius: 28, backgroundColor: "#EDE9FE", alignItems: "center", justifyContent: "center" },
  title: { fontSize: 20, fontWeight: "700", textAlign: "center" },
  sub: { fontSize: 14, textAlign: "center", lineHeight: 20 },
  notice: { fontSize: 13, lineHeight: 18, backgroundColor: "rgba(245,158,11,0.15)", padding: 10, borderRadius: 10 },
  label: { fontSize: 13, fontWeight: "600", marginTop: 4 },
  field: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 12, paddingHorizontal: 14, fontSize: 16 },
  code: { width: "100%", borderWidth: 1, borderRadius: 12, paddingVertical: 12, fontSize: 24, letterSpacing: 10, textAlign: "center", fontWeight: "700" },
  error: { color: "#DC2626", fontSize: 13, textAlign: "center" },
  info: { fontSize: 13, textAlign: "center" },
  small: { fontSize: 12, textAlign: "center" },
  primary: { width: "100%", backgroundColor: "#7C3AED", borderRadius: 12, paddingVertical: 15, alignItems: "center", marginTop: 4 },
  primaryText: { color: "#FFFFFF", fontSize: 16, fontWeight: "600" },
  link: { fontSize: 13, fontWeight: "600", textAlign: "right" },
  later: { fontSize: 13, paddingVertical: 2, textAlign: "center" },
});
