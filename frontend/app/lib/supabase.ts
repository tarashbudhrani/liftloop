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

export async function fetchMe(accessToken: string): Promise<Me | null> {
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
}
