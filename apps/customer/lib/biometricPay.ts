/**
 * Confirm payments with Face ID / fingerprint instead of typing the PIN (server: app.services.biometric_pay).
 *
 * Turning it on (with the PIN) gives this phone a random key. The key is stored in the keychain / keystore with
 * `requireAuthentication`, so the operating system itself asks for Face ID or a fingerprint before releasing it,
 * and it is wiped if the phone's biometrics change. For each payment the server issues a single-use challenge
 * (2 minutes); the app answers HMAC-SHA256(key, challenge) in the payment's PIN field. The key never leaves the
 * phone again. Web browsers have no device biometrics, so the PIN is used there.
 */
import { Platform } from "react-native";
import * as Crypto from "expo-crypto";
import * as SecureStore from "expo-secure-store";
import AsyncStorage from "@react-native-async-storage/async-storage";
import { API_BASE } from "./config";
import { getAuthHeader, getBiometricType, isBiometricAvailable } from "./auth";

const KEY_ID = "bukkapay_biopay_key_id";        // not secret: which key this phone holds
const KEY_SECRET = "bukkapay_biopay_secret";    // secret: behind the device's biometrics
const SECRET_OPTS: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
  requireAuthentication: true,
  authenticationPrompt: "Confirm payment",
};

const native = () => Platform.OS === "ios" || Platform.OS === "android";

/** This phone can do biometric payments (hardware, enrolled biometrics, OS-protected keychain). */
export async function biometricPayAvailable(): Promise<boolean> {
  if (!native()) return false;
  try {
    return (await isBiometricAvailable()) && SecureStore.canUseBiometricAuthentication();
  } catch {
    return false;
  }
}

export async function biometricPayEnabled(): Promise<boolean> {
  if (!native()) return false;
  return !!(await AsyncStorage.getItem(KEY_ID).catch(() => null));
}

/** The server id of this phone's key, if biometric payments are on here. */
export async function currentBiometricKeyId(): Promise<string | null> {
  return native() ? AsyncStorage.getItem(KEY_ID).catch(() => null) : null;
}

export async function biometricLabel(): Promise<string> {
  try {
    const t = await getBiometricType();
    return t === "Biometric" ? "biometrics" : t;
  } catch {
    return "biometrics";
  }
}

async function call(path: string, init: RequestInit = {}) {
  const res = await fetch(API_BASE + path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(await getAuthHeader()), ...(init.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.error || "Something went wrong"), { status: res.status });
  return body;
}

/** Turn on: the PIN proves it's the customer; the key is stored behind the phone's biometrics. */
export async function enableBiometricPay(pin: string): Promise<void> {
  if (!(await biometricPayAvailable())) throw new Error("Set up Face ID or a fingerprint on this phone first");
  const { keyId, secret } = await call("/api/auth/biometric-pay/enroll", {
    method: "POST",
    body: JSON.stringify({ pin, platform: Platform.OS, name: Platform.OS === "ios" ? "iPhone" : "Android phone" }),
  });
  try {
    await SecureStore.setItemAsync(KEY_SECRET, secret, SECRET_OPTS);
  } catch (e) {
    await call(`/api/auth/biometric-pay/keys/${keyId}`, { method: "DELETE" }).catch(() => {});
    throw new Error("Couldn't save the key on this phone. Check that Face ID / fingerprint is set up.");
  }
  await AsyncStorage.setItem(KEY_ID, keyId);
}

async function forgetLocally() {
  await AsyncStorage.removeItem(KEY_ID).catch(() => {});
  await SecureStore.deleteItemAsync(KEY_SECRET, { keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY })
    .catch(() => {});
}

/** Turn off on this phone (and on the server). */
export async function disableBiometricPay(): Promise<void> {
  const keyId = await AsyncStorage.getItem(KEY_ID).catch(() => null);
  if (keyId) await call(`/api/auth/biometric-pay/keys/${keyId}`, { method: "DELETE" }).catch(() => {});
  await forgetLocally();
}

function hex(buf: ArrayBuffer): string {
  return Array.from(new Uint8Array(buf)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

const utf8 = (s: string) => new TextEncoder().encode(s);

/** HMAC-SHA256 (RFC 2104) on top of expo-crypto's SHA-256. */
async function hmacSha256(key: string, message: string): Promise<string> {
  const block = 64;
  let k = utf8(key);
  if (k.length > block) k = new Uint8Array(await Crypto.digest(Crypto.CryptoDigestAlgorithm.SHA256, k));
  const padded = new Uint8Array(block);
  padded.set(k);
  const inner = new Uint8Array(block + utf8(message).length);
  const outerKey = new Uint8Array(block);
  for (let i = 0; i < block; i++) {
    inner[i] = padded[i] ^ 0x36;
    outerKey[i] = padded[i] ^ 0x5c;
  }
  inner.set(utf8(message), block);
  const innerHash = new Uint8Array(await Crypto.digest(Crypto.CryptoDigestAlgorithm.SHA256, inner));
  const outer = new Uint8Array(block + innerHash.length);
  outer.set(outerKey);
  outer.set(innerHash, block);
  return hex(await Crypto.digest(Crypto.CryptoDigestAlgorithm.SHA256, outer));
}

/**
 * Ask the phone for Face ID / fingerprint and return the confirmation to send as the payment's `pin`,
 * or null if the customer cancelled, biometrics failed, or this phone's key is gone (then: use the PIN).
 */
export async function confirmWithBiometrics(): Promise<string | null> {
  const keyId = await AsyncStorage.getItem(KEY_ID).catch(() => null);
  if (!keyId) return null;
  let challenge: string;
  try {
    challenge = (await call("/api/auth/biometric-pay/challenge", { method: "POST", body: JSON.stringify({ keyId }) }))
      .challenge;
  } catch (e: any) {
    if (e?.status === 404) await forgetLocally(); // turned off elsewhere (PIN change, password reset, removed)
    return null;
  }
  let secret: string | null = null;
  try {
    secret = await SecureStore.getItemAsync(KEY_SECRET, SECRET_OPTS); // the OS shows Face ID / fingerprint here
  } catch {
    return null; // cancelled or failed: the customer types the PIN instead
  }
  if (!secret) {
    await forgetLocally(); // wiped by the OS (biometrics changed on this phone)
    return null;
  }
  return `bio1.${keyId}.${challenge}.${await hmacSha256(secret, challenge)}`;
}
