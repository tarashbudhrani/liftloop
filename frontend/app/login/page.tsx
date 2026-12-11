"use client";

import { useState } from "react";
import { supabase, supabaseConfigured } from "../lib/supabase";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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
    const { error } = await sb.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    if (error) setError(error.message);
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
            <button className="btn btn-secondary auth-google" onClick={signInGoogle}>
              Continue with Google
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
