import AsyncStorage from "@react-native-async-storage/async-storage";
import { Platform } from "react-native";
import * as LocalAuthentication from "expo-local-authentication";
import * as SecureStore from "expo-secure-store";
import { API_BASE } from "./config";

export interface User {
  id: number;
  email: string;
  username: string;
  name: string;
  phone?: string | null;
  /** The number was confirmed with a texted code; only then can people pay this account by number. */
  phoneVerified?: boolean;
  /** The email was confirmed with an emailed code. */
  verified?: boolean;
  walletId?: string | null;
  loyaltyPoints?: number;
  avatarColor?: string | null;
  language?: string | null;
  countryCode?: string | null;
  createdAt?: string | null;
}

const AUTH_TOKEN = "bukkapay_token";
const CURRENT_USER = "bukkapay_user";
const BIOMETRIC_ENABLED = "bukkapay_biometric_enabled";
const BIOMETRIC_CREDENTIALS = "bukkapay_biometric_creds";

type AuthListener = () => void;
const listeners: AuthListener[] = [];

export const authEvents = {
  on(_event: string, fn: AuthListener) {
    listeners.push(fn);
  },
  off(_event: string, fn: AuthListener) {
    const idx = listeners.indexOf(fn);
    if (idx !== -1) listeners.splice(idx, 1);
  },
  emit(_event: string) {
    listeners.forEach((fn) => fn());
  },
};

export async function setAuthToken(token: string) {
  await AsyncStorage.setItem(AUTH_TOKEN, token);
}

export async function setAuth(token: string, user: User) {
  await setAuthToken(token);
  await setCurrentUser(user);
}

export async function getAuthToken(): Promise<string | null> {
  return await AsyncStorage.getItem(AUTH_TOKEN);
}

export async function clearAuthToken() {
  await AsyncStorage.removeItem(AUTH_TOKEN);
  await AsyncStorage.removeItem(CURRENT_USER);
  authEvents.emit("authStateChanged");
}

export async function setCurrentUser(user: User) {
  await AsyncStorage.setItem(CURRENT_USER, JSON.stringify(user));
  authEvents.emit("authStateChanged");
}

export async function getCurrentUser(): Promise<User | null> {
  const user = await AsyncStorage.getItem(CURRENT_USER);
  return user ? JSON.parse(user) : null;
}

export async function signup(
  email: string, username: string, password: string, name: string, phone: string | undefined,
  countryCode: string | undefined, residenceCountry: string, acceptTerms: boolean, preferredLanguage = "en",
) {
  const res = await fetch(API_BASE + "/api/auth/signup", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      email: email.trim().toLowerCase(), username: username.trim().replace(/^@/, ""), password, name: name.trim(),
      phone, countryCode, residenceCountry, acceptTerms, preferredLanguage,
    }),
  });

  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.error || "Signup failed");
  }

  const data = await res.json();
  await setAuthToken(data.token);
  await setCurrentUser(data.user);
  return data;
}

export async function login(email: string, password: string) {
  const res = await fetch(API_BASE + "/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
  });

  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.error || "Login failed");
  }

  const data = await res.json();
  await setAuthToken(data.token);
  await setCurrentUser(data.user);
  return data;
}

export async function logout() {
  // Stop this device's alerts before the session ends, so the next person
  // to sign in here never sees them.
  try { await (await import("./push")).disablePush(); } catch {}
  const token = await getAuthToken();
  if (token) {
    try {
      await fetch(API_BASE + "/api/auth/logout", {
        method: "POST",
        headers: { "Authorization": `Bearer ${token}` },
      });
    } catch (e) {
      console.error("Logout error:", e);
    }
  }
  await clearAuthToken();
}

export async function getAuthHeader(): Promise<Record<string, string>> {
  const token = await getAuthToken();
  // The server decides what is available per platform (e.g. app-store rules for digital goods).
  const platform = { "X-Client-Platform": Platform.OS === "ios" || Platform.OS === "android" ? Platform.OS : "web" };
  return token ? { "Authorization": `Bearer ${token}`, ...platform } : platform;
}

export async function isBiometricAvailable(): Promise<boolean> {
  // Device biometrics exist only in the iPhone / Android apps (not in a web browser).
  if (Platform.OS !== "ios" && Platform.OS !== "android") return false;
  const compatible = await LocalAuthentication.hasHardwareAsync();
  if (!compatible) return false;
  const enrolled = await LocalAuthentication.isEnrolledAsync();
  return enrolled;
}

export async function getBiometricType(): Promise<string> {
  const types = await LocalAuthentication.supportedAuthenticationTypesAsync();
  if (types.includes(LocalAuthentication.AuthenticationType.FACIAL_RECOGNITION)) {
    return "Face ID";
  }
  if (types.includes(LocalAuthentication.AuthenticationType.FINGERPRINT)) {
    return "Fingerprint";
  }
  if (types.includes(LocalAuthentication.AuthenticationType.IRIS)) {
    return "Iris";
  }
  return "Biometric";
}

export async function authenticateWithBiometric(): Promise<boolean> {
  const result = await LocalAuthentication.authenticateAsync({
    promptMessage: "Sign in to BukkaPay",
    fallbackLabel: "Use password",
    cancelLabel: "Cancel",
    disableDeviceFallback: false,
  });
  return result.success;
}

/*
 * Biometric sign-in uses a device credential, never the password: turning it on asks the server for a
 * secret for this phone, kept in the keychain/keystore (this device only, unlocked). Signing in releases
 * it only after Face ID / fingerprint, and the server rotates it every time. Turning it off, a password
 * reset or "remove device" in Security settings revokes it on the server.
 */
type BiometricCreds = { deviceId: string; secret: string; email?: string } | { email: string; password: string };
const SECURE_OPTS = { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY };

async function readCreds(): Promise<BiometricCreds | null> {
  const raw = await SecureStore.getItemAsync(BIOMETRIC_CREDENTIALS).catch(() => null);
  return raw ? JSON.parse(raw) : null;
}

async function saveDevice(deviceId: string, secret: string, email?: string) {
  await SecureStore.setItemAsync(BIOMETRIC_CREDENTIALS, JSON.stringify({ deviceId, secret, email }), SECURE_OPTS);
  await AsyncStorage.setItem(BIOMETRIC_ENABLED, "true");
}

/** Turn on biometric sign-in for this phone. Proof: the account password (or the PIN for Google/Apple accounts). */
export async function enableBiometricLogin(proof: { password?: string; pin?: string }) {
  if (!(await isBiometricAvailable())) throw new Error("Set up Face ID or a fingerprint on this phone first");
  if (!(await authenticateWithBiometric())) throw new Error("Biometric authentication failed");
  const res = await fetch(API_BASE + "/api/auth/biometric/enroll", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
    body: JSON.stringify({ name: Platform.OS === "ios" ? "iPhone" : "Android phone", platform: Platform.OS, ...proof }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Couldn't turn on biometric sign-in");
  const me = await getCurrentUser();
  await saveDevice(data.deviceId, data.secret, me?.email);
}

export async function disableBiometricLogin() {
  const creds = await readCreds();
  if (creds && "deviceId" in creds) {
    await fetch(API_BASE + `/api/auth/biometric/devices/${creds.deviceId}`, {
      method: "DELETE", headers: await getAuthHeader(),
    }).catch(() => undefined);  // signed out or offline: the server copy expires with the next password reset
  }
  await AsyncStorage.setItem(BIOMETRIC_ENABLED, "false");
  await SecureStore.deleteItemAsync(BIOMETRIC_CREDENTIALS).catch(() => undefined);
}

export async function isBiometricLoginEnabled(): Promise<boolean> {
  const val = await AsyncStorage.getItem(BIOMETRIC_ENABLED);
  return val === "true" && !!(await readCreds());
}

export async function biometricLogin(): Promise<any> {
  const creds = await readCreds();
  if (!creds) throw new Error("No saved credentials");
  if (!(await authenticateWithBiometric())) throw new Error("Biometric authentication failed");

  if ("password" in creds) {
    // Older app versions kept the password on the phone: sign in once, move to a device credential, delete it.
    const signedIn = await login(creds.email, creds.password);
    await SecureStore.deleteItemAsync(BIOMETRIC_CREDENTIALS).catch(() => undefined);
    try {
      const res = await fetch(API_BASE + "/api/auth/biometric/enroll", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
        body: JSON.stringify({ name: Platform.OS === "ios" ? "iPhone" : "Android phone", platform: Platform.OS, password: creds.password }),
      });
      const data = await res.json();
      if (res.ok) await saveDevice(data.deviceId, data.secret, creds.email);
      else await AsyncStorage.setItem(BIOMETRIC_ENABLED, "false");
    } catch {
      await AsyncStorage.setItem(BIOMETRIC_ENABLED, "false");
    }
    return signedIn;
  }

  const res = await fetch(API_BASE + "/api/auth/biometric/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ deviceId: creds.deviceId, secret: creds.secret }),
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) {
    await AsyncStorage.setItem(BIOMETRIC_ENABLED, "false");
    await SecureStore.deleteItemAsync(BIOMETRIC_CREDENTIALS).catch(() => undefined);
    throw new Error(data.error || "Biometric sign-in was turned off. Sign in with your password.");
  }
  if (!res.ok) throw new Error(data.error || "Couldn't sign in");
  await saveDevice(creds.deviceId, data.deviceSecret, creds.email);  // rotated by the server
  await setAuth(data.token, data.user);
  return data;
}

export type BiometricDevice = { id: string; name: string; platform: string; createdAt: string; lastUsedAt: string | null };
export const biometricDevices = () => authedFetch<BiometricDevice[]>("GET", "/api/auth/biometric/devices");
export const removeBiometricDevice = (id: string) => authedFetch("DELETE", `/api/auth/biometric/devices/${id}`);

async function authedFetch<T = any>(method: string, path: string): Promise<T> {
  const res = await fetch(API_BASE + path, { method, headers: await getAuthHeader() });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Something went wrong");
  return data as T;
}

export type SocialProvider = "google" | "apple";

export type SocialSignInBody =
  | { provider: "google"; idToken: string; name?: string }
  | { provider: "google"; accessToken: string; name?: string }
  | { provider: "apple"; identityToken: string; nonce: string; name?: string };

export type SocialSignInResult = { status: "signed_in"; data: any } | { status: "needs_profile" };

/** Exchange a Google or Apple ID token for a BukkaPay session. A brand-new
 * account first needs a country of residence and accepted terms; the API
 * answers 428 for that and the caller retries with `profile` filled in. */
export async function socialSignIn(
  body: SocialSignInBody,
  profile?: { residenceCountry: string; acceptTerms: boolean; username: string; phone: string },
): Promise<SocialSignInResult> {
  const { provider, ...rest } = body;
  const res = await fetch(API_BASE + `/api/auth/${provider}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...rest, ...(profile ?? {}) }),
  });
  if (res.status === 428) return { status: "needs_profile" };
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.error || `${provider === "google" ? "Google" : "Apple"} sign-in failed`);
  }
  const data = await res.json();
  await setAuthToken(data.token);
  await setCurrentUser(data.user);
  return { status: "signed_in", data };
}

export async function requestOtp(email: string) {
  const res = await fetch(API_BASE + "/api/auth/otp/request", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email }),
  });

  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.error || "OTP request failed");
  }

  return await res.json();
}

export async function verifyOtp(email: string, code: string) {
  const res = await fetch(API_BASE + "/api/auth/otp/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, code }),
  });

  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.error || "OTP verification failed");
  }

  // A verified email code confirms the address and signs the customer in.
  const data = await res.json();
  if (data.token) {
    await setAuthToken(data.token);
    await setCurrentUser(data.user);
  }
  return data;
}

/* ─── Mobile number & email changes (codes) ──────────────────────────────── */

async function authed<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(API_BASE + path, {
    method,
    headers: { "Content-Type": "application/json", ...(await getAuthHeader()) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err: any = new Error(data.error || "Something went wrong. Please try again.");
    err.status = res.status;
    throw err;
  }
  return data as T;
}

/** Keep every field stored at sign-in; take the server's newer values on top. */
async function mergeCurrentUser(updated: any) {
  const current = (await getCurrentUser()) || ({} as any);
  await setCurrentUser({ ...current, ...updated });
}

export type CodeSent = { sentTo: string; expiresIn: number; resendIn?: number };

/** Text a 6-digit code to the number already on the account, to confirm it. */
export const sendPhoneCode = () => authed<CodeSent>("POST", "/api/auth/phone/send-code", {});

export async function verifyPhoneCode(code: string) {
  const user = await authed<any>("POST", "/api/auth/phone/verify", { code });
  await mergeCurrentUser(user);
  return user;
}

/* Changing the email or mobile number: the customer types the CURRENT value and the new one; a code goes
   to each, and the change happens only when both codes come back with the password (or PIN). */
export type ContactKind = "email" | "phone";
export type ContactChange = {
  id: string; kind: ContactKind; status: string; oldChannel: ContactKind; oldDestination: string;
  newValue: string; newDestination: string; initiatedBy: "customer" | "admin"; expiresAt: string; attemptsLeft: number;
};

export const startContactChange = (kind: ContactKind, oldValue: string, newValue: string) =>
  authed<ContactChange>("POST", "/api/auth/contact-change", { kind, oldValue, newValue });

export const getPendingContactChange = async () =>
  (await authed<{ request: ContactChange | null }>("GET", "/api/auth/contact-change/pending")).request;

export const resendContactChangeCode = (id: string, side: "old" | "new") =>
  authed<{ sentTo: string }>("POST", `/api/auth/contact-change/${id}/resend`, { side });

export const cancelContactChange = (id: string) => authed("POST", `/api/auth/contact-change/${id}/cancel`, {});

export async function completeContactChange(id: string, codes: { oldCode: string; newCode: string },
                                            proof: { password?: string; pin?: string }) {
  const user = await authed<any>("POST", `/api/auth/contact-change/${id}/complete`, { ...codes, ...proof });
  await mergeCurrentUser(user);
  // Biometric sign-in replays the saved email and password: keep the email current.
  const creds = await SecureStore.getItemAsync(BIOMETRIC_CREDENTIALS).catch(() => null);
  if (creds) {
    const saved = JSON.parse(creds);
    await SecureStore.setItemAsync(BIOMETRIC_CREDENTIALS, JSON.stringify({ ...saved, email: user.email }));
  }
  return user;
}

/** The signed-in user as the server sees it now (phone/email verified, …), saved locally. */
export async function refreshCurrentUser() {
  const me = await authed<any>("GET", "/api/auth/me");
  await mergeCurrentUser(me);
  return me;
}
