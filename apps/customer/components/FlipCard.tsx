/**
 * Balances are private by default: a card opens on its BukkaPay face (no money shown) and flips to the balance
 * side only when the customer taps it. It flips back by itself after a short while, when the screen loses focus
 * and when the app goes to the background, so a balance is never left on screen or in the app switcher.
 * A tap flips; there is no swipe, so the card never scrolls or slides.
 */
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Animated, AppState, Platform, Pressable, StyleSheet, type StyleProp, type ViewStyle } from "react-native";
import { useFocusEffect } from "expo-router";

const AUTO_HIDE_MS = 20_000;
const nativeDriver = Platform.OS !== "web";

export function useBalanceReveal() {
  const [revealed, setRevealed] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const hide = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setRevealed(false);
  }, []);
  const toggle = useCallback(() => {
    setRevealed((r) => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = r ? null : setTimeout(() => setRevealed(false), AUTO_HIDE_MS);
      return !r;
    });
  }, []);

  useEffect(() => {
    const sub = AppState.addEventListener("change", (s) => { if (s !== "active") hide(); });
    return () => { sub.remove(); if (timer.current) clearTimeout(timer.current); };
  }, [hide]);
  useFocusEffect(useCallback(() => hide, [hide])); // leaving the screen hides it again

  return { revealed, toggle, hide };
}

interface FlipCardProps {
  revealed: boolean;
  onPress: () => void;
  front: ReactNode;        // shown by default: brand only, never a balance
  back: ReactNode;         // the balance side
  style?: StyleProp<ViewStyle>;
  disabled?: boolean;
  label?: string;          // what the card is, for screen readers ("Main wallet card")
}

export default function FlipCard({ revealed, onPress, front, back, style, disabled, label = "Wallet card" }: FlipCardProps) {
  const turn = useRef(new Animated.Value(revealed ? 1 : 0)).current;
  useEffect(() => {
    Animated.timing(turn, { toValue: revealed ? 1 : 0, duration: 420, useNativeDriver: nativeDriver }).start();
  }, [revealed, turn]);

  const frontTurn = turn.interpolate({ inputRange: [0, 1], outputRange: ["0deg", "180deg"] });
  const backTurn = turn.interpolate({ inputRange: [0, 1], outputRange: ["180deg", "360deg"] });
  // Opacity switch at the half-turn as well, for platforms that ignore backfaceVisibility.
  const frontOpacity = turn.interpolate({ inputRange: [0, 0.5, 0.501, 1], outputRange: [1, 1, 0, 0] });
  const backOpacity = turn.interpolate({ inputRange: [0, 0.5, 0.501, 1], outputRange: [0, 0, 1, 1] });

  return (
    <Pressable onPress={onPress} disabled={disabled} style={style} accessibilityRole="button"
      accessibilityLabel={revealed ? `${label}, balance shown` : `${label}, balance hidden`}
      accessibilityHint={disabled ? undefined : revealed ? "Tap to hide the balance" : "Tap to show the balance"}
      accessibilityState={{ expanded: revealed }}>
      <Animated.View style={[styles.face, { opacity: frontOpacity, transform: [{ perspective: 1000 }, { rotateY: frontTurn }] }]}
        pointerEvents="box-none" importantForAccessibility={revealed ? "no-hide-descendants" : "auto"}
        accessibilityElementsHidden={revealed}>
        {front}
      </Animated.View>
      <Animated.View style={[styles.face, styles.back, { opacity: backOpacity, transform: [{ perspective: 1000 }, { rotateY: backTurn }] }]}
        pointerEvents={revealed ? "box-none" : "none"} importantForAccessibility={revealed ? "auto" : "no-hide-descendants"}
        accessibilityElementsHidden={!revealed}>
        {revealed ? back : null /* nothing about the balance is even rendered until asked for */}
      </Animated.View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  face: { backfaceVisibility: "hidden" },
  back: { ...StyleSheet.absoluteFillObject },
});
