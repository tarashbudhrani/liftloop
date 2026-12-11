"use client";

import { useEffect, useState, type ReactNode } from "react";
import { fetchMe, supabase, supabaseConfigured, type Me } from "../lib/supabase";

/**
 * Auth gate for the app shell.
 * - Supabase configured + no session -> redirect to /login.
 * - Supabase not configured -> public demo, with a subtle badge in the
 *   sidebar (SidebarAuth). Never a fake signed-in state.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<"checking" | "ok">(
    supabaseConfigured ? "checking" : "ok",
  );

  useEffect(() => {
    if (!supabaseConfigured) return;
    const sb = supabase();
    if (!sb) return;
    let cancelled = false;
    sb.auth.getSession().then(({ data }) => {
      if (cancelled) return;
      if (!data.session) {
        window.location.replace("/login");
      } else {
        setState("ok");
      }
    });
    const { data: sub } = sb.auth.onAuthStateChange((_event, session) => {
      if (!session) window.location.replace("/login");
      else setState("ok");
    });
    return () => {
      cancelled = true;
      sub.subscription.unsubscribe();
    };
  }, []);

  if (state === "checking") {
    return (
      <div className="shell">
        <main className="main">
          <div className="page">
            <div className="empty">
              <h2>Checking your session…</h2>
            </div>
          </div>
        </main>
      </div>
    );
  }
  return <>{children}</>;
}

/** Sidebar footer: signed-in user + companies + sign out, or demo badge.
 * Renders from the Supabase session itself (email available instantly);
 * company memberships from the backend are an async enhancement only —
 * the sign-out action must never wait on /api/me. */
export function SidebarAuth() {
  const [email, setEmail] = useState<string | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    if (!supabaseConfigured) return;
    const sb = supabase();
    if (!sb) return;
    let cancelled = false;
    const apply = (session: { user: { email?: string | null }; access_token: string } | null) => {
      if (cancelled) return;
      // Mirror the access token to a cookie so server components can
      // forward it to the API for company-workspace scoping. Same
      // exposure class as the localStorage session Supabase already
      // keeps; cleared on sign-out.
      if (session) {
        document.cookie = `liftloop_access_token=${session.access_token}; path=/; max-age=3600; samesite=lax`;
      } else {
        document.cookie = "liftloop_access_token=; path=/; max-age=0; samesite=lax";
      }
      setEmail(session?.user.email ?? null);
      if (session) {
        fetchMe(session.access_token).then((m) => {
          if (!cancelled && m) setMe(m);
        });
      } else {
        setMe(null);
      }
    };
    sb.auth.getSession().then(({ data }) => apply(data.session));
    const { data: sub } = sb.auth.onAuthStateChange((_event, session) =>
      apply(session),
    );
    return () => {
      cancelled = true;
      sub.subscription.unsubscribe();
    };
  }, []);

  if (!supabaseConfigured) {
    return (
      <div className="sidebar-auth">
        <span className="badge badge-dark">Demo · auth not configured</span>
        <a className="sidebar-signout" href="/login">
          Sign in
        </a>
      </div>
    );
  }
  if (!email) return null;
  const initials = email.slice(0, 2).toUpperCase();
  return (
    <div className="sidebar-auth">
      <div className="sidebar-user">
        <span className="sidebar-avatar" aria-hidden>
          {initials}
        </span>
        <span className="sidebar-auth-email" title={email}>
          {email}
        </span>
      </div>
      {me?.memberships.map((m) => (
        <div key={m.id} className="sidebar-auth-company">
          <span>{m.company?.name ?? "Company"}</span>
          <span className="badge badge-dark">{m.role.replace("_", " ")}</span>
        </div>
      ))}
      <button
        className="sidebar-signout"
        disabled={signingOut}
        onClick={async () => {
          setSigningOut(true);
          await supabase()?.auth.signOut();
          window.location.replace("/login");
        }}
      >
        {signingOut ? "Signing out…" : "Sign out"}
      </button>
    </div>
  );
}
