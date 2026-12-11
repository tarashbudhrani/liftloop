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

/** Sidebar footer: signed-in user + their companies, or demo badge. */
export function SidebarAuth() {
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    if (!supabaseConfigured) return;
    const sb = supabase();
    if (!sb) return;
    sb.auth.getSession().then(async ({ data }) => {
      if (data.session) setMe(await fetchMe(data.session.access_token));
    });
  }, []);

  if (!supabaseConfigured) {
    return (
      <div className="sidebar-auth">
        <span className="badge badge-dark">Demo · auth not configured</span>
        <a className="sidebar-auth-link" href="/login">
          Sign in
        </a>
      </div>
    );
  }
  if (!me) return null;
  return (
    <div className="sidebar-auth">
      <div className="sidebar-auth-email">{me.user.email}</div>
      {me.memberships.map((m) => (
        <div key={m.id} className="sidebar-auth-company">
          <span>{m.company?.name ?? "Company"}</span>
          <span className="badge badge-dark">{m.role.replace("_", " ")}</span>
        </div>
      ))}
      <button
        className="sidebar-auth-link"
        onClick={async () => {
          await supabase()?.auth.signOut();
          window.location.replace("/login");
        }}
      >
        Sign out
      </button>
    </div>
  );
}
