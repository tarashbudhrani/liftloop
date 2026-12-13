import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { fetchWithColdStartRetry } from "./retry-fetch";

/**
 * Browser Supabase client. Uses only the publishable anon key — the
 * service-role key never reaches the frontend. When the env vars are
 * unset the app runs in public demo mode and says so; it never fakes
 * a signed-in state.
 */
const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

export const supabaseConfigured = Boolean(url && anonKey);

let client: SupabaseClient | null = null;

export function supabase(): SupabaseClient | null {
  if (!supabaseConfigured) return null;
  if (!client) {
    client = createClient(url as string, anonKey as string, {
      auth: { persistSession: true, detectSessionInUrl: true },
    });
  }
  return client;
}

/** Backend API base for browser-side calls (team/invite screens). */
export const browserApiUrl =
  process.env.NEXT_PUBLIC_AGENT_API_URL ?? "http://localhost:8000";

export type Membership = {
  id: string;
  role: string;
  status: string;
  company: { id: string; name: string; slug: string; dataset_source?: string } | null;
};

export type Me = {
  user: { id: string; email: string | null };
  memberships: Membership[];
};

// /api/me is asked for by the sidebar (twice: getSession +
// onAuthStateChange) and the Team screen. Dedupe in-flight calls and
// cache the result briefly per token so one page load makes at most
// one /api/me request. Membership changes appear within the TTL.
const ME_CACHE_TTL_MS = 30_000;
let meCache: { token: string; at: number; promise: Promise<Me | null> } | null =
  null;

export function fetchMe(accessToken: string): Promise<Me | null> {
  if (
    meCache &&
    meCache.token === accessToken &&
    Date.now() - meCache.at < ME_CACHE_TTL_MS
  ) {
    return meCache.promise;
  }
  const promise = (async (): Promise<Me | null> => {
    try {
      // Cold-start tolerant: a sleeping free-tier backend must not
      // read as "signed out / no companies" on first load.
      const r = await fetchWithColdStartRetry(`${browserApiUrl}/api/me`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      });
      if (!r.ok) return null;
      return (await r.json()) as Me;
    } catch {
      return null;
    }
  })();
  meCache = { token: accessToken, at: Date.now(), promise };
  return promise;
}
