"use client";

import { useEffect, useState } from "react";
import { supabase, supabaseConfigured } from "../lib/supabase";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [googleBusy, setGoogleBusy] = useState(false);

  // OAuth failures can land back here (or on /auth/callback) with error
  // params instead of an error object — surface them in plain words.
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const h = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const raw = q.get("error_description") || h.get("error_description") || q.get("error") || h.get("error");
    if (raw) setError(friendlyAuthError(raw));
  }, []);

  async function signIn(e: React.FormEvent) {
    e.preventDefault();
    const sb = supabase();
    if (!sb) return;
    setBusy(true);
    setError(null);
    const { error } = await sb.auth.signInWithPassword({ email, password });
    setBusy(false);
    if (error) setError(error.message);
    else window.location.replace("/");
  }

  async function signInGoogle() {
    const sb = supabase();
    if (!sb) return;
    setError(null);
    setGoogleBusy(true);
    const { error } = await sb.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    // On success the browser leaves for Google's account picker; we only
    // get here when it fails before redirecting (e.g. provider disabled).
    if (error) {
      setGoogleBusy(false);
      setError(friendlyAuthError(error.message));
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="brand auth-brand">
          <div className="brand-mark">
            <svg width={17} height={17} viewBox="0 0 24 24" fill="none" aria-hidden>
              <path d="M20.5 12a8.5 8.5 0 1 1-2.49-6.01" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" />
              <path d="M21 3.5v4h-4" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div>
            <div className="brand-name dark">LiftLoop</div>
            <div className="brand-tag dark">Incrementality, always on</div>
          </div>
        </div>

        <h1 className="auth-title">Sign in to your company</h1>
        <p className="auth-sub">
          Growth leaders, analysts, and approvers sign in here. New here?
          Ask your company&apos;s growth leader for an invite.
        </p>

        {!supabaseConfigured ? (
          <div className="auth-setup">
            <strong>Auth is not configured on this deployment yet.</strong>
            <p>
              The public demo is open without sign-in. To enable real
              accounts and invites, set{" "}
              <code>NEXT_PUBLIC_SUPABASE_URL</code> and{" "}
              <code>NEXT_PUBLIC_SUPABASE_ANON_KEY</code> (see DEPLOY.md
              section G).
            </p>
            <a className="btn btn-primary" href="/">
              Continue to the demo
            </a>
          </div>
        ) : (
          <>
            <button className="btn btn-secondary auth-google" onClick={signInGoogle} disabled={googleBusy}>
              {googleBusy ? "Opening Google…" : "Continue with Google"}
            </button>
            <div className="auth-divider">or with email</div>
            <form onSubmit={signIn} className="auth-form">
              <label>
                Email
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  autoComplete="email"
                  placeholder="you@company.com"
                />
              </label>
              <label>
                Password
                <input
                  type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  autoComplete="current-password"
                  placeholder="••••••••"
                />
              </label>
              {error && <div className="auth-error">{error}</div>}
              <button className="btn btn-primary" type="submit" disabled={busy}>
                {busy ? "Signing in…" : "Sign in"}
              </button>
            </form>
          </>
        )}
      </div>
    </div>
  );
}

/** Plain-words auth errors; raw provider messages never reach the user. */
function friendlyAuthError(raw: string): string {
  const m = raw.toLowerCase();
  if (m.includes("provider is not enabled") || m.includes("unsupported provider") || m.includes("validation_failed")) {
    return "Google sign-in isn't enabled on this deployment yet — please sign in with email and password.";
  }
  if (m.includes("otp_expired") || m.includes("expired")) {
    return "That sign-in link has expired. Please sign in with email and password, or ask for a fresh invite.";
  }
  if (m.includes("access_denied")) {
    return "Google sign-in was cancelled. You can try again or use email and password.";
  }
  return "Sign-in didn't complete. Please try again, or use email and password.";
}
