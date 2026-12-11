import { ApiError, PageHead, Shell } from "../components/shell";
import { TeamPanel } from "../components/team";
import { getWorkspaces, pickWorkspace } from "../lib/api";

export default async function TeamPage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  const params = await searchParams;
  let workspaces, active;
  try {
    workspaces = await getWorkspaces();
    active = pickWorkspace(workspaces, params.workspace);
    if (!active) throw new Error("no workspace");
  } catch {
    return <ApiError />;
  }
  return (
    <Shell workspaces={workspaces} active={active} activeNav="team">
      <PageHead
        title="Team"
        sub="One platform, many companies. Each person sees only their own company's workspace."
      />
      <TeamPanel />
    </Shell>
  );
}
