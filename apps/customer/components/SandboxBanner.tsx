import { Text, View } from "react-native";
import { SANDBOX } from "../lib/config";

/** Shown on every screen of the sandbox build (EXPO_PUBLIC_SANDBOX=1): test money only, codes are 000000. */
export default function SandboxBanner() {
  if (!SANDBOX) return null;
  return (
    <View accessibilityRole="alert" style={{ backgroundColor: "#F59E0B", paddingVertical: 6, paddingHorizontal: 12 }}>
      <Text style={{ color: "#1F1300", fontWeight: "700", fontSize: 12, textAlign: "center" }}>
        SANDBOX · test money only · email and SMS codes are 000000 · don't use real documents
      </Text>
    </View>
  );
}
