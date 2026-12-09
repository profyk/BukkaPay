import { Stack } from "expo-router";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "../lib/queryClient";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { ThemeProvider } from "../lib/ThemeContext";
import { CurrencyProvider } from "../lib/CurrencyContext";
import { ErrorBoundary } from "../components/ErrorBoundary";
import { installIdempotency } from "../lib/idempotency";
import { installSessionGuard } from "../lib/sessionGuard";
import PushBridge from "../components/PushBridge";
import SandboxBanner from "../components/SandboxBanner";
import RatePrompt from "../components/RatePrompt";

// Every payment request carries an Idempotency-Key (see lib/idempotency).
installIdempotency();
// An expired session sends the customer to sign in instead of showing "Unauthorized" everywhere.
installSessionGuard();

export default function RootLayout() {
  return (
    <ErrorBoundary>
      <SafeAreaProvider>
        <QueryClientProvider client={queryClient}>
          <ThemeProvider>
            <CurrencyProvider>
              <PushBridge />
              <SandboxBanner />
              <RatePrompt />
              <Stack screenOptions={{ headerShown: false }}>
                <Stack.Screen name="(tabs)" />
                <Stack.Screen name="(auth)" />
                <Stack.Screen name="(screens)" />
                <Stack.Screen name="pay" />
                <Stack.Screen name="trade" />
                <Stack.Screen name="claim" />
                <Stack.Screen name="+not-found" />
              </Stack>
            </CurrencyProvider>
          </ThemeProvider>
        </QueryClientProvider>
      </SafeAreaProvider>
    </ErrorBoundary>
  );
}
