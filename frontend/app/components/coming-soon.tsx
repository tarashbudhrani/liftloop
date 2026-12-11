import { ApiError, PageHead, Shell } from "./shell";
import { getWorkspaces, pickWorkspace } from "../lib/api";

export async function ComingSoonPage({
  searchParams,
  navKey,
  title,
  headline,
  body,
  icon,
}: {
  searchParams: Promise<{ workspace?: string }>;
  navKey: string;
  title: string;
  headline: string;
  body: string;
  icon: React.ReactNode;
}) {
  const { workspace: param } = await searchParams;
  let workspaces, active;
  try {
    workspaces = await getWorkspaces();
    active = pickWorkspace(workspaces, param);
    if (!active) throw new Error("no workspace");
  } catch {
    return <ApiError />;
  }
  return (
    <Shell workspaces={workspaces} active={active} activeNav={navKey}>
      <PageHead title={title} />
      <div className="empty">
        <div className="empty-icon">{icon}</div>
        <h2>{headline}</h2>
        <p>{body}</p>
        <p style={{ marginTop: 18 }}>
          <a className="btn btn-secondary" href={`/channel-truth?workspace=${active.id}`}>
            See Channel Truth
          </a>
        </p>
      </div>
    </Shell>
  );
}

export const soonIcons = {
  proposals: (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M9 3h6M10 3v6.3L4.8 19a2 2 0 0 0 1.8 3h10.8a2 2 0 0 0 1.8-3L14 9.3V3" />
      <path d="M7.5 15h9" />
    </svg>
  ),
  tests: (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
      <circle cx="12" cy="12" r="2.2" />
      <path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3" />
      <circle cx="12" cy="12" r="7" strokeDasharray="3 4" />
    </svg>
  ),
  memos: (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d="M6 2.5h9L20 7.5v14H6z" />
      <path d="M14.5 2.5v5.5H20M9.5 13h6M9.5 17h6" />
    </svg>
  ),
};
