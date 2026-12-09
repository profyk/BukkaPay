/** One escrow: confirm the goods arrived, open a dispute, download receipts. */
import { useState } from "react";
import { ActivityIndicator, ScrollView, StyleSheet, Text, TextInput, TouchableOpacity, View } from "react-native";
import { Ionicons } from "@expo/vector-icons";
import { useLocalSearchParams, useRouter } from "expo-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { addEscrowEvidence, confirmGoods, disputeEscrow, fetchEscrow, releasePart, shareReceipt } from "../lib/trade";
import { getCurrency } from "../lib/currency";
import { useTheme } from "../lib/ThemeContext";
import { useToast } from "../hooks/use-toast";
import PinPrompt from "../components/PinPrompt";
import { askForRating } from "../lib/feedback";

const PRIMARY = "#7C3AED";
const EVENT_LABEL: Record<string, string> = {
  funded: "You paid into escrow", buyer_confirmed: "You confirmed the goods", delivery_verified: "Delivery verified",
  released: "Released to the supplier", disputed: "Dispute opened", resolved_release: "Trade desk paid the supplier",
  resolved_refund: "Trade desk refunded you", refunded: "Refunded", auto_released: "Released automatically",
  shipped: "Supplier shipped", delivered: "Supplier proved delivery", evidence: "Evidence added",
  part_released: "You paid part early", resolved_split: "Trade desk split the money",
};
const docList = (v: string) => v.split(/[\n,]+/).map((d) => d.trim()).filter(Boolean);

export default function EscrowDetail() {
  const router = useRouter();
  const qc = useQueryClient();
  const { colors } = useTheme();
  const { toast } = useToast();
  const { ref } = useLocalSearchParams<{ ref: string }>();
  const { data: e, isLoading, refetch } = useQuery({ queryKey: ["escrow", ref], queryFn: () => fetchEscrow(String(ref)), enabled: !!ref });
  const [pinOpen, setPinOpen] = useState(false);
  const [disputing, setDisputing] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [claim, setClaim] = useState("");
  const [docs, setDocs] = useState("");
  const [partOpen, setPartOpen] = useState(false);
  const [part, setPart] = useState("");
  const [partPin, setPartPin] = useState(false);
  const [evidence, setEvidence] = useState("");
  const delivered = !!e?.deliveredAt;
  const minReason = delivered ? 30 : 10;

  const after = () => { refetch(); qc.invalidateQueries({ queryKey: ["escrows"] }); };
  const confirm = async (pin: string) => { await confirmGoods(String(ref), pin); setPinOpen(false); after(); toast({ title: "Supplier paid" }); askForRating("after_escrow_release"); };
  const dispute = async () => {
    setBusy(true);
    try {
      await disputeEscrow(String(ref), reason, { claimedRefund: claim.trim() || undefined, documentIds: docList(docs) });
      setDisputing(false); after(); toast({ title: "Dispute opened", description: "BukkaPay's trade desk will review both sides' evidence." });
    }
    catch (err: any) { toast({ title: "Couldn't open dispute", description: err.message, variant: "destructive" }); }
    finally { setBusy(false); }
  };

  const payPart = async (pin: string) => {
    await releasePart(String(ref), part.trim(), pin, "Paid early from the app");
    setPartPin(false); setPartOpen(false); setPart(""); after(); toast({ title: "Part paid to your supplier", description: "The rest stays protected in escrow." });
  };
  const sendEvidence = async () => {
    setBusy(true);
    try { await addEscrowEvidence(String(ref), evidence); setEvidence(""); after(); toast({ title: "Evidence added" }); }
    catch (err: any) { toast({ title: "Couldn't add evidence", description: err.message, variant: "destructive" }); }
    finally { setBusy(false); }
  };

  return (
    <View style={[st.container, { backgroundColor: colors.background }]}>
      <View style={[st.header, { backgroundColor: PRIMARY }]}>
        <TouchableOpacity onPress={() => router.back()} style={st.back} accessibilityLabel="Back"><Ionicons name="arrow-back" size={24} color="#fff" /></TouchableOpacity>
        <Text style={st.headerTitle}>Escrow</Text>
        <View style={{ width: 40 }} />
      </View>
      {isLoading || !e ? <ActivityIndicator color={PRIMARY} style={{ marginTop: 40 }} /> : (
        <ScrollView contentContainerStyle={st.body}>
          <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <Text style={{ color: colors.textMuted }}>{e.reference}</Text>
            <Text style={{ color: colors.text, fontSize: 30, fontWeight: "800", marginTop: 4 }}>{getCurrency(e.currency).symbol}{e.amount}</Text>
            <Text style={{ color: colors.textMuted, textTransform: "capitalize", marginTop: 2 }}>{e.status}</Text>
            {e.paidFrom && <Text style={{ color: colors.textMuted, marginTop: 6 }}>Paid {getCurrency(e.paidFrom.currency).symbol}{e.paidFrom.amount} from your {e.paidFrom.currency} wallet</Text>}
            {Number(e.released ?? 0) > 0 && <Text style={{ color: colors.textMuted, marginTop: 6 }}>Paid to supplier so far: {getCurrency(e.currency).symbol}{e.released} · still held: {getCurrency(e.currency).symbol}{e.held}</Text>}
            {Number(e.refunded ?? 0) > 0 && <Text style={{ color: colors.textMuted, marginTop: 6 }}>Refunded to you: {getCurrency(e.currency).symbol}{e.refunded}</Text>}
            {e.status === "funded" && e.shippedAt && !delivered && <Text style={{ color: colors.text, marginTop: 6 }}>📦 Shipped {format(new Date(e.shippedAt), "d MMM")}{e.deliveryProof?.shipped?.tracking ? ` · tracking ${e.deliveryProof.shipped.tracking}` : ""}</Text>}
            {e.status === "funded" && e.autoReleaseAt && (
              <Text style={{ color: delivered ? "#B45309" : colors.textMuted, marginTop: 6, fontWeight: delivered ? "700" : "400" }}>
                {delivered ? `The supplier proved delivery. Confirm or report a problem by ${format(new Date(e.autoReleaseAt), "d MMM, HH:mm")} — otherwise the money is released to them.`
                  : `If you don't confirm or dispute, it's released to the supplier on ${format(new Date(e.autoReleaseAt), "d MMM yyyy")}.`}
              </Text>
            )}
            {delivered && e.deliveryProof?.delivered?.note && <Text style={{ color: colors.textMuted, marginTop: 4 }}>Their proof: {e.deliveryProof.delivered.note}</Text>}
            {e.disputeReason && <Text style={{ color: "#DC2626", marginTop: 6 }}>Dispute: {e.disputeReason}{e.claimedRefund ? ` (asking ${getCurrency(e.currency).symbol}${e.claimedRefund} back)` : ""}</Text>}
            {e.resolutionNote && <Text style={{ color: colors.text, marginTop: 6 }}>Resolution: {e.resolutionNote}</Text>}
          </View>

          {e.status === "funded" && !disputing && (
            <>
              <TouchableOpacity style={st.primary} onPress={() => setPinOpen(true)}>
                <Ionicons name="checkmark-done" size={18} color="#fff" /><Text style={st.primaryText}>I've received my goods — pay the supplier</Text>
              </TouchableOpacity>
              {!partOpen ? (
                <TouchableOpacity onPress={() => setPartOpen(true)}><Text style={st.link}>Pay a deposit or part now</Text></TouchableOpacity>
              ) : (
                <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
                  <Text style={{ color: colors.text, fontWeight: "700" }}>Pay part now</Text>
                  <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 2 }}>Helps your supplier with cash flow (e.g. a deposit before shipping). The rest stays protected. Up to {getCurrency(e.currency).symbol}{e.held ?? e.amount}.</Text>
                  <TextInput value={part} onChangeText={setPart} keyboardType="decimal-pad" placeholder="Amount" placeholderTextColor={colors.textMuted}
                    style={[st.input, { minHeight: 0, color: colors.text, borderColor: colors.border }]} accessibilityLabel="Amount to pay now" />
                  <TouchableOpacity style={[st.primary, !(Number(part) > 0) && { opacity: 0.5 }]} disabled={!(Number(part) > 0)} onPress={() => setPartPin(true)}>
                    <Text style={st.primaryText}>Pay {part ? `${getCurrency(e.currency).symbol}${part}` : ""} to the supplier</Text>
                  </TouchableOpacity>
                  <TouchableOpacity onPress={() => setPartOpen(false)}><Text style={[st.link, { color: colors.textMuted }]}>Cancel</Text></TouchableOpacity>
                </View>
              )}
              <TouchableOpacity onPress={() => setDisputing(true)}><Text style={[st.link, { color: "#DC2626" }]}>There's a problem</Text></TouchableOpacity>
            </>
          )}
          {e.status === "disputed" && (
            <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>Add evidence</Text>
              <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 2 }}>Photos, delivery notes, messages — BukkaPay's trade desk decides from both sides' evidence and can split the money if only part of the order is wrong.</Text>
              <TextInput value={evidence} onChangeText={setEvidence} multiline placeholder="What does it show?" placeholderTextColor={colors.textMuted}
                style={[st.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="Evidence" />
              <TouchableOpacity style={[st.primary, (evidence.trim().length < 5 || busy) && { opacity: 0.5 }]} disabled={evidence.trim().length < 5 || busy} onPress={sendEvidence}>
                <Text style={st.primaryText}>Add evidence</Text>
              </TouchableOpacity>
            </View>
          )}
          {disputing && (
            <View style={[st.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Text style={{ color: colors.text, fontWeight: "700" }}>What went wrong?</Text>
              <TextInput value={reason} onChangeText={setReason} multiline placeholder="e.g. Only 6 of 10 bags arrived at Kopfontein"
                placeholderTextColor={colors.textMuted} style={[st.input, { color: colors.text, borderColor: colors.border }]} accessibilityLabel="Dispute reason" />
              {delivered && <Text style={{ color: colors.textMuted, fontSize: 12 }}>The supplier proved delivery, so explain exactly what's wrong (at least 30 characters) or add documents.</Text>}
              <TextInput value={claim} onChangeText={setClaim} keyboardType="decimal-pad" placeholder={`Refund you're asking for (optional, up to ${e.held ?? e.amount})`}
                placeholderTextColor={colors.textMuted} style={[st.input, { minHeight: 0, color: colors.text, borderColor: colors.border }]} accessibilityLabel="Refund amount asked for" />
              <TextInput value={docs} onChangeText={setDocs} multiline placeholder="Documents or photo links (one per line, optional)"
                placeholderTextColor={colors.textMuted} style={[st.input, { minHeight: 60, color: colors.text, borderColor: colors.border }]} accessibilityLabel="Evidence documents" />
              <TouchableOpacity style={[st.primary, { backgroundColor: "#DC2626" }, ((reason.trim().length < minReason && !docList(docs).length) || reason.trim().length < 10 || busy) && { opacity: 0.5 }]}
                disabled={(reason.trim().length < minReason && !docList(docs).length) || reason.trim().length < 10 || busy} onPress={dispute}>
                <Text style={st.primaryText}>Open dispute</Text>
              </TouchableOpacity>
              <Text style={{ color: colors.textMuted, fontSize: 12, marginTop: 6 }}>The money stays in escrow while BukkaPay's trade desk reviews it.</Text>
            </View>
          )}

          <Text style={[st.section, { color: colors.text }]}>Timeline</Text>
          {e.events?.map((ev, i) => (
            <View key={i} style={st.event}>
              <View style={st.dot} />
              <View style={{ flex: 1 }}>
                <Text style={{ color: colors.text, fontWeight: "600" }}>{EVENT_LABEL[ev.event] ?? ev.event}</Text>
                <Text style={{ color: colors.textMuted, fontSize: 12 }}>{format(new Date(ev.at), "d MMM yyyy, HH:mm")}{ev.note ? ` · ${ev.note}` : ""}</Text>
              </View>
            </View>
          ))}

          <Text style={[st.section, { color: colors.text }]}>Receipts</Text>
          {e.receipts?.map((r) => (
            <TouchableOpacity key={r.number} onPress={() => shareReceipt(r.number).catch((err) => toast({ title: err.message, variant: "destructive" }))}
              style={[st.card, st.receipt, { backgroundColor: colors.card, borderColor: colors.border }]}>
              <Ionicons name="document-text-outline" size={22} color={PRIMARY} />
              <View style={{ flex: 1 }}>
                <Text style={{ color: colors.text, fontWeight: "600" }}>{r.number}</Text>
                <Text style={{ color: colors.textMuted, fontSize: 12 }}>{r.kind.replace(/_/g, " ")} · {format(new Date(r.issuedAt), "d MMM yyyy")}</Text>
              </View>
              <Ionicons name="share-outline" size={20} color={colors.textMuted} />
            </TouchableOpacity>
          ))}
        </ScrollView>
      )}
      <PinPrompt visible={pinOpen} title="Pay the supplier" onCancel={() => setPinOpen(false)} onSubmit={confirm} />
      <PinPrompt visible={partPin} title="Pay part now" onCancel={() => setPartPin(false)} onSubmit={payPart} />
    </View>
  );
}

const st = StyleSheet.create({
  container: { flex: 1 },
  header: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingTop: 48, paddingBottom: 16, paddingHorizontal: 12 },
  back: { width: 40, height: 40, alignItems: "center", justifyContent: "center" },
  headerTitle: { color: "#fff", fontSize: 18, fontWeight: "700" },
  body: { padding: 16, gap: 12, paddingBottom: 48 },
  card: { borderWidth: 1, borderRadius: 18, padding: 16 },
  input: { borderWidth: 1, borderRadius: 12, padding: 12, fontSize: 15, minHeight: 90, marginVertical: 10, textAlignVertical: "top" },
  primary: { backgroundColor: PRIMARY, borderRadius: 14, paddingVertical: 16, flexDirection: "row", gap: 8, alignItems: "center", justifyContent: "center", paddingHorizontal: 12 },
  primaryText: { color: "#fff", fontSize: 15, fontWeight: "700", textAlign: "center" },
  link: { color: PRIMARY, fontWeight: "600", textAlign: "center", marginTop: 4 },
  section: { fontSize: 16, fontWeight: "700", marginTop: 8 },
  event: { flexDirection: "row", gap: 12, alignItems: "flex-start" },
  dot: { width: 10, height: 10, borderRadius: 5, backgroundColor: PRIMARY, marginTop: 5 },
  receipt: { flexDirection: "row", alignItems: "center", gap: 12 },
});
