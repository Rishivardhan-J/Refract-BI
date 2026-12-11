/** Auth. The API decides whether sign-in is required (`/api/health` -> auth: "dev" | "jwks" | "secret"). Supabase is
 *  loaded lazily and only when its env vars are present, so a plain checkout runs with no account. Only standard JWT
 *  bearer tokens cross the wire, so swapping providers means changing this file, not the API. */
import type { Session, SupabaseClient } from "@supabase/supabase-js";
import { create } from "zustand";

const URL_ = import.meta.env.VITE_SUPABASE_URL as string | undefined;
const KEY = import.meta.env.VITE_SUPABASE_ANON_KEY as string | undefined;
export const supabaseConfigured = (): boolean => !!URL_ && !!KEY;

interface AuthState { email: string | null; ready: boolean; setSession: (s: Session | null) => void; markReady: () => void }
export const useAuth = create<AuthState>((set) => ({
  email: null, ready: false,
  setSession: (s) => set({ email: s?.user.email ?? null, ready: true }),
  markReady: () => set({ ready: true }),
}));

let client: Promise<SupabaseClient> | null = null;
function sb(): Promise<SupabaseClient> {
  if (!client) {
    client = import("@supabase/supabase-js").then(({ createClient }) => {
      const c = createClient(URL_!, KEY!, { auth: { persistSession: true, autoRefreshToken: true } });
      c.auth.onAuthStateChange((_e, s) => useAuth.getState().setSession(s));
      return c;
    });
  }
  return client;
}

/** Load any stored session (call once at start-up when the API requires auth). */
export async function initAuth(): Promise<void> {
  if (!supabaseConfigured()) { useAuth.getState().markReady(); return; }
  const { data } = await (await sb()).auth.getSession();
  useAuth.getState().setSession(data.session);
}

export async function getToken(): Promise<string | null> {
  if (!supabaseConfigured()) return null;
  try { return (await (await sb()).auth.getSession()).data.session?.access_token ?? null; } catch { return null; }
}

export async function signIn(email: string, password: string): Promise<void> {
  const { error } = await (await sb()).auth.signInWithPassword({ email, password });
  if (error) throw new Error(error.message);
}

/** Returns true if the account is created and signed in, false if the user must confirm their email first. */
export async function signUp(email: string, password: string): Promise<boolean> {
  const { data, error } = await (await sb()).auth.signUp({ email, password });
  if (error) throw new Error(error.message);
  return !!data.session;
}

export async function signOut(): Promise<void> {
  await (await sb()).auth.signOut();
  useAuth.getState().setSession(null);
}

/** The API rejected our token (expired / revoked): drop to the sign-in screen. */
export function sessionExpired(): void {
  if (supabaseConfigured()) void signOut().catch(() => useAuth.getState().setSession(null));
}
