import { Stack } from "expo-router";
import RequireAuth from "../../components/RequireAuth";

export default function ScreensLayout() {
  return (
    <RequireAuth>
      <Stack
        screenOptions={{
          headerShown: false,
          animation: "slide_from_right",
        }}
      />
    </RequireAuth>
  );
}
