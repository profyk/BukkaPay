/**
 * Sign-in gate for the signed-in parts of the app (tabs and screens).
 *
 * Without it, opening e.g. app.bukkapay.com/wallet while signed out showed the
 * screen with "Couldn't load your card · Unauthorized" instead of sign-in. A
 * few screens are public on purpose (resetting a password, About).
 */
import { useEffect, useState, type ReactNode } from "react";
import { ActivityIndicator, View } from "react-native";
import { Redirect, usePathname } from "expo-router";
import { authEvents, getAuthToken } from "../lib/auth";

const PUBLIC_PATHS = ["/forgot-password", "/reset-password", "/about"];

export default function RequireAuth({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [state, setState] = useState<"checking" | "in" | "out">("checking");

  useEffect(() => {
    let alive = true;
    const check = () => getAuthToken().then((t) => { if (alive) setState(t ? "in" : "out"); }).catch(() => alive && setState("out"));
    check();
    authEvents.on("authStateChanged", check);
    return () => { alive = false; authEvents.off("authStateChanged", check); };
  }, []);

  if (PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(p + "/"))) return <>{children}</>;
  if (state === "checking") {
    return (
      <View style={{ flex: 1, justifyContent: "center", alignItems: "center" }}>
        <ActivityIndicator size="large" color="#7C3AED" />
      </View>
    );
  }
  if (state === "out") {
    return <Redirect href={{ pathname: "/(auth)/login", params: pathname && pathname !== "/" ? { returnTo: pathname } : {} } as any} />;
  }
  return <>{children}</>;
}
