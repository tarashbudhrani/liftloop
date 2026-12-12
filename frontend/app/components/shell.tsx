import type { ReactNode } from "react";
import { AuthGate, SidebarAuth } from "./auth";
import { ReloadButton } from "./reload-button";
import {
  switcherWorkspaces,
  workspaceBadge,
  workspaceDisplayName,
  type Workspace,
} from "../lib/api";

function LoopMark({ size = 17 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden>
      <path
        d="M20.5 12a8.5 8.5 0 1 1-2.49-6.01"
        stroke="currentColor"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      <path
        d="M21 3.5v4h-4"
        stroke="currentColor"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const icon = (path: ReactNode) => (
  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    {path}
  </svg>
);

export const NAV = [
  {
    key: "overview",
    label: "Overview",
    href: "/",
    icon: icon(<><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" /><rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>),
  },
  {
    key: "channel-truth",
    label: "Channel Truth",
    href: "/channel-truth",
    icon: icon(<><path d="M3 20h18" /><path d="M6 20v-6M11 20V9M16 20v-9M21 20V5" /></>),
  },
  {
    key: "proposals",
    label: "Test Proposals",
    href: "/proposals",
    soon: true,
    icon: icon(<><path d="M9 3h6M10 3v6.3L4.8 19a2 2 0 0 0 1.8 3h10.8a2 2 0 0 0 1.8-3L14 9.3V3" /><path d="M7.5 15h9" /></>),
  },
  {
    key: "tests",
    label: "Live Tests",
    href: "/tests",
    soon: true,
    icon: icon(<><circle cx="12" cy="12" r="2.2" /><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3" /><circle cx="12" cy="12" r="7" strokeDasharray="3 4" /></>),
  },
  {
    key: "memos",
    label: "Decision Memos",
    href: "/memos",
    soon: true,
    icon: icon(<><path d="M6 2.5h9L20 7.5v14H6z" /><path d="M14.5 2.5v5.5H20M9.5 13h6M9.5 17h6" /></>),
  },
  {
    key: "connections",
    label: "Connections",
    href: "/connections",
    icon: icon(<><path d="M9 17H7a5 5 0 0 1 0-10h2M15 7h2a5 5 0 0 1 0 10h-2" /><path d="M8 12h8" /></>),
  },
  {
    key: "team",
    label: "Team",
    href: "/team",
    icon: icon(<><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20c.8-3.2 3.4-5 6.5-5s5.7 1.8 6.5 5" /><path d="M16 5.5a3.5 3.5 0 0 1 0 6.2M18.5 15.4c1.6.7 2.7 2.2 3.1 4.6" /></>),
  },
];

export function Shell({
  workspaces,
  active,
  activeNav,
  children,
}: {
  workspaces: Workspace[];
  active: Workspace;
  activeNav: string;
  children: ReactNode;
}) {
  const badge = workspaceBadge(active);
  const activePath = NAV.find((n) => n.key === activeNav)?.href ?? "/";
  return (
    <AuthGate>
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <LoopMark />
          </div>
          <div>
            <div className="brand-name">LiftLoop</div>
            <div className="brand-tag">Incrementality, always on</div>
          </div>
        </div>

        <details className="ws-switch">
          <summary aria-label="Switch workspace">
            <span className="ws-avatar">{workspaceDisplayName(active).charAt(0)}</span>
            <span className="ws-current">
              <span className="ws-current-name">{workspaceDisplayName(active)}</span>
              <br />
              <span className="ws-current-sub">{badge.label} workspace</span>
            </span>
            <svg className="ws-chevrons" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
              <path d="m8 9 4-4 4 4M8 15l4 4 4-4" />
            </svg>
          </summary>
          <div className="ws-menu" role="menu">
            {switcherWorkspaces(workspaces).map((w) => {
              const b = workspaceBadge(w);
              return (
                <a key={w.id} href={`${activePath}?workspace=${w.id}`} role="menuitem">
                  <span className="ws-avatar">{workspaceDisplayName(w).charAt(0)}</span>
                  <span className="ws-menu-name">{workspaceDisplayName(w)}</span>
                  <span className="badge badge-dark">{b.label}</span>
                  {w.id === active.id && (
                    <svg className="check" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
                      <path d="M20 6 9 17l-5-5" />
                    </svg>
                  )}
                </a>
              );
            })}
          </div>
        </details>

        <nav className="side-nav" aria-label="Product">
          <div className="side-nav-label">Measure</div>
          {NAV.slice(0, 2).map((n) => (
            <a
              key={n.key}
              href={`${n.href}?workspace=${active.id}`}
              className={`side-link${activeNav === n.key ? " active" : ""}`}
            >
              {n.icon}
              {n.label}
            </a>
          ))}
          <div className="side-nav-label">Experiment</div>
          {NAV.slice(2, 5).map((n) => (
            <a
              key={n.key}
              href={`${n.href}?workspace=${active.id}`}
              className={`side-link${activeNav === n.key ? " active" : ""}`}
            >
              {n.icon}
              {n.label}
              {n.soon && <span className="soon">Soon</span>}
            </a>
          ))}
          <div className="side-nav-label">Workspace</div>
          {NAV.slice(5).map((n) => (
            <a
              key={n.key}
              href={`${n.href}?workspace=${active.id}`}
              className={`side-link${activeNav === n.key ? " active" : ""}`}
            >
              {n.icon}
              {n.label}
            </a>
          ))}
        </nav>

        <div className="sidebar-foot">
          <SidebarAuth />
          <strong>Bayesian MMM + geo tests</strong>
          <br />
          Human approval at every gate.
        </div>
      </aside>
      <main className="main">
        <div className="page">{children}</div>
      </main>
    </div>
    </AuthGate>
  );
}

export function PageHead({
  title,
  sub,
  badge,
  actions,
}: {
  title: string;
  sub?: string;
  badge?: { label: string; tone: string };
  actions?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div>
        <h1 className="page-title">
          {title}{" "}
          {badge && (
            <span className={`badge badge-${badge.tone}`} style={{ verticalAlign: "middle" }}>
              {badge.label}
            </span>
          )}
        </h1>
        {sub && <div className="page-sub">{sub}</div>}
      </div>
      {actions && <div className="head-actions">{actions}</div>}
    </div>
  );
}

export function ApiError() {
  return (
    <div className="shell">
      <main className="main">
        <div className="page">
          <div className="empty">
            <div className="empty-icon">
              <LoopMark size={24} />
            </div>
            <h2>LiftLoop can’t reach its API</h2>
            <p>
              We waited and retried while the measurement engine woke up, but
              the backend still isn’t answering. It may need another moment —
              reload to try again.
            </p>
            <div className="empty-actions">
              <ReloadButton />
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
