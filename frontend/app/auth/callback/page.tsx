"use client";

import { useEffect, useState } from "react";
import { supabase, supabaseConfigured } from "../../lib/supabase";

/**
 * Landing page for Supabase auth redirects:
 * - Invite / recovery links arrive with type=invite|recovery in the URL
 *   hash: the person sets their password here, then enters the app.
 * - Google OAuth returns with a session: straight into the app.
 */
export default function AuthCallbackPage() {
  const [needsPassword, setNeedsPassword] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!supabaseConfigured) {
      window.location.replace("/login");
      return;
    }
    const hash = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const query = new URLSearchParams(window.location.search);
    const authError =
      hash.get("error_description") || query.get("error_description") ||
      hash.get("error") || query.get("error");
    if (authError) {
      window.location.replace(
        `/login?error=${encodeURIComponent(authError)}`,
      );
      return;
    }
    const type = hash.get("type");
    const sb = supabase();
    if (!sb) return;
    // supabase-js parses the hash session automatically
    // (detectSessionInUrl). Give it a tick, then decide.
    const t = setTimeout(async () => {
      const { data } = await sb.auth.getSession();
      if (!data.session) {
        window.location.replace("/login");
      } else if (type === "invite" || type === "recovery") {
        setNeedsPassword(true);
      } else {
        window.location.replace("/");
      }
    }, 400);
    return () => clearTimeout(t);
  }, []);

  async function setNewPassword(e: React.FormEvent) {
    e.preventDefault();
    const sb = supabase();
    if (!sb) return;
    setBusy(true);
    setError(null);
    const { error } = await sb.auth.updateUser({ password });
    setBusy(false);
    if (error) setError(error.message);
    else window.location.replace("/");
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <h1 className="auth-title">
          {needsPassword ? "Welcome to LiftLoop" : "Signing you in…"}
        </h1>
        {needsPassword ? (
          <>
            <p className="auth-sub">
              Your invite is confirmed. Set a password to finish creating
              your account — your company workspace will be waiting.
            </p>
            <form onSubmit={setNewPassword} className="auth-form">
              <label>
                New password
                <input
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="new-password"
                  placeholder="At least 8 characters"
                />
              </label>
              {error && <div className="auth-error">{error}</div>}
              <button className="btn btn-primary" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Set password and enter LiftLoop"}
              </button>
            </form>
          </>
        ) : (
          <p className="auth-sub">One moment while we confirm your session.</p>
        )}
      </div>
    </div>
  );
}
