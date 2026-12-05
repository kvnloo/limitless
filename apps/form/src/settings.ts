// Connection settings: the Form server URL and its token. Native keeps them in the keychain/keystore; the web
// build (screenshots, desktop use on the tailnet) keeps them in localStorage. The token is never bundled.
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";

export interface Settings { server: string; token: string }

const KEY = "limitless-form-settings";
const DEFAULT_SERVER = process.env.EXPO_PUBLIC_FORM_SERVER ?? "";

let cached: Settings | null = null;

function clean(s: Partial<Settings>): Settings {
  return { server: (s.server ?? DEFAULT_SERVER).trim().replace(/\/+$/, ""), token: (s.token ?? "").trim() };
}

export async function getSettings(): Promise<Settings> {
  if (cached) return cached;
  const raw = Platform.OS === "web" ? globalThis.localStorage?.getItem(KEY) : await SecureStore.getItemAsync(KEY);
  cached = clean(raw ? JSON.parse(raw) : {});
  return cached;
}

export async function saveSettings(s: Partial<Settings>): Promise<Settings> {
  cached = clean({ ...(await getSettings()), ...s });
  const raw = JSON.stringify(cached);
  if (Platform.OS === "web") globalThis.localStorage?.setItem(KEY, raw);
  else await SecureStore.setItemAsync(KEY, raw);
  return cached;
}
