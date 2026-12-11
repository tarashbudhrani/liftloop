"use client";

import { useCallback, useEffect, useState } from "react";
import {
  browserApiUrl,
  fetchMe,
  supabase,
  supabaseConfigured,
  type Me,
} from "../lib/supabase";
import { fetchWithColdStartRetry } from "../lib/retry-fetch";

type Member = {
  id: string;
  invited_email: string;
  role: string;
  status: string;
};

const ROLE_LABEL: Record<string, string> = {
  growth_leader: "Growth leader",
  analyst: "Analyst",
  client_approver: "Client approver",
  admin: "Admin",
};

export function TeamPanel() {
  const [me, setMe] = useState<Me | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [companyId, setCompanyId] = useState<string>("");
  const [members, setMembers] = useState<Member[]>([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("analyst");
  const [notice, setNotice] = useState<{ tone: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const loadMembers = useCallback(async (tok: string, cid: string) => {
    const r = await fetchWithColdStartRetry(
      `${browserApiUrl}/api/companies/${cid}/members`,
      { headers: { Authorization: `Bearer ${tok}` } }
    );
    if (r.ok) setMembers((await r.json()).members ?? []);
  }, []);

  useEffect(() => {
    if (!supabaseConfigured) {
      setLoaded(true);
      return;
    }
    const sb = supabase();
    if (!sb) return;
    sb.auth.getSession().then(async ({ data }) => {
      if (!data.session) {
        setLoaded(true);
        return;
      }
      setToken(data.session.access_token);
      const meData = await fetchMe(data.session.access_token);
      setMe(meData);
      const first = meData?.memberships.find((m) => m.company)?.company?.id;
      if (first) {
        setCompanyId(first);
        await loadMembers(data.session.access_token, first);
      }
      setLoaded(true);
    });
  }, [loadMembers]);

  if (!supabaseConfigured) {
    return (
      <div className="card">
        <div className="card-title">Team &amp; invites</div>
        <p className="card-sub">
          Auth is not configured on this deployment yet, so there are no
          accounts to manage. Once Supabase is connected (DEPLOY.md
          section G), growth leaders invite real people by email from
          here — each person sees only their own company.
        </p>
      </div>
    );
  }
  if (!loaded) return <div className="card">Loading your team…</div>;
  if (!me || me.memberships.length === 0) {
    return (
      <div className="card">
        <div className="card-title">No company yet</div>
        <p className="card-sub">
          You&apos;re signed in as {me?.user.email ?? "—"}, but no company
          membership is linked to this account. Ask your growth leader to
          invite this exact email address.
        </p>
      </div>
    );
  }

  const myRole = me.memberships.find((m) => m.company?.id === companyId)?.role;
  const canInvite = myRole === "growth_leader" || myRole === "admin";

  async function invite(e: React.FormEvent) {
    e.preventDefault();
    if (!token || !companyId) return;
    setBusy(true);
    setNotice(null);
    try {
      const r = await fetch(`${browserApiUrl}/api/companies/${companyId}/invite`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ email, role }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) {
        setNotice({ tone: "red", text: body.detail ?? `Invite failed (${r.status}).` });
      } else {
        setNotice({ tone: "green", text: body.note ?? "Invite sent." });
        setEmail("");
        await loadMembers(token, companyId);
      }
    } catch {
      setNotice({ tone: "red", text: "Could not reach the LiftLoop API." });
    }
    setBusy(false);
  }

  return (
    <>
      <div className="card">
        <div className="card-head">
          <div>
            <div className="card-title">Team</div>
            <div className="card-sub">
              Everyone here sees only this company&apos;s workspace.
            </div>
          </div>
          <select
            className="team-select"
            value={companyId}
            onChange={async (e) => {
              setCompanyId(e.target.value);
              if (token) await loadMembers(token, e.target.value);
            }}
            aria-label="Company"
          >
            {me.memberships
              .filter((m) => m.company)
              .map((m) => (
                <option key={m.id} value={m.company!.id}>
                  {m.company!.name}
                </option>
              ))}
          </select>
        </div>
        <table className="team-table">
          <thead>
            <tr><th>Email</th><th>Role</th><th>Status</th></tr>
          </thead>
          <tbody>
            {members.map((m) => (
              <tr key={m.id}>
                <td>{m.invited_email}</td>
                <td>{ROLE_LABEL[m.role] ?? m.role}</td>
                <td>
                  <span className={`badge badge-${m.status === "active" ? "green" : "amber"}`}>
                    {m.status === "active" ? "Active" : "Invited"}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="card-title">Invite by email</div>
        <p className="card-sub">
          They&apos;ll get a real invite email, set a password, and land in
          this company — nothing else.
        </p>
        {canInvite ? (
          <form onSubmit={invite} className="team-invite">
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="teammate@company.com"
              aria-label="Invite email"
            />
            <select value={role} onChange={(e) => setRole(e.target.value)} aria-label="Role">
              <option value="growth_leader">Growth leader</option>
              <option value="analyst">Analyst</option>
              <option value="client_approver">Client approver</option>
            </select>
            <button className="btn btn-primary" type="submit" disabled={busy}>
              {busy ? "Sending…" : "Send invite"}
            </button>
          </form>
        ) : (
          <p className="card-sub">
            Only a growth leader or admin can invite people. Your role here
            is {ROLE_LABEL[myRole ?? ""] ?? myRole}.
          </p>
        )}
        {notice && (
          <div className={`auth-error ${notice.tone === "green" ? "auth-ok" : ""}`}>
            {notice.text}
          </div>
        )}
      </div>
    </>
  );
}
