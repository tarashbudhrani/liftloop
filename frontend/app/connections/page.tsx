import { ConnectButton } from "../components/connect";
import { ApiError, PageHead, Shell } from "../components/shell";
import {
  API_URL,
  fetchJson,
  getWorkspaces,
  num,
  pickWorkspace,
  type Connector,
} from "../lib/api";

// Backend cold starts + company summaries must fit inside the function
// budget; without this the platform kills the render mid-stream and
// the loading skeleton never resolves.
export const maxDuration = 60;


const PROVIDER_STYLE: Record<string, { bg: string; mark: string }> = {
  meta_ads: { bg: "linear-gradient(135deg,#1877f2,#0a4fd6)", mark: "M" },
  google_ads: { bg: "linear-gradient(135deg,#ea4335,#c5221f)", mark: "G" },
  ga4_bigquery: { bg: "linear-gradient(135deg,#f9ab00,#e37400)", mark: "GA" },
  sample_trial: { bg: "linear-gradient(135deg,#4f46e5,#7c3aed)", mark: "S" },
  kaggle_favorita: { bg: "linear-gradient(135deg,#0f766e,#115e59)", mark: "F" },
  kaggle_walmart: { bg: "linear-gradient(135deg,#0071ce,#004f9f)", mark: "W" },
  kaggle_rossmann: { bg: "linear-gradient(135deg,#c8102e,#8f0b21)", mark: "R" },
};

function statusPill(c: Connector): { label: string; tone: string } {
  if (c.status === "connected_live") return { label: "Connected", tone: "green" };
  if (c.oauth?.authorized) return { label: "Authorized · sync pending", tone: "amber" };
  if (c.status === "trial") return { label: "Trial", tone: "amber" };
  if (c.status === "pending_credentials")
    return { label: "Pending credentials", tone: "gray" };
  if (c.status === "ready") return { label: "Ready to load", tone: "amber" };
  if (c.status === "configured_not_pulled")
    return { label: "Ready to sync", tone: "amber" };
  return { label: "Not connected", tone: "gray" };
}

const RESULT_NOTICES: Record<string, { tone: string; text: string }> = {
  authorized: {
    tone: "green",
    text: "Authorization complete. Account selection and first sync are next — data appears once rows are stored.",
  },
  denied: { tone: "amber", text: "Authorization was declined. Nothing was connected." },
  bad_state: { tone: "red", text: "That connect link expired or was invalid. Try again." },
  no_code: { tone: "red", text: "The provider didn’t return an authorization code. Try again." },
  exchange_failed: {
    tone: "red",
    text: "Token exchange failed. Check the app credentials and try again.",
  },
};

export default async function ConnectionsPage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string; connect?: string; result?: string }>;
}) {
  const params = await searchParams;
  let workspaces, connectors: Connector[], active;
  try {
    // Independent fetches: run them together, not one after another.
    [workspaces, connectors] = await Promise.all([
      getWorkspaces(),
      fetchJson<{ connectors: Connector[] }>("/api/connectors").then(
        (r) => r.connectors
      ),
    ]);
    active = pickWorkspace(workspaces, params.workspace);
    if (!active) throw new Error("no workspace");
  } catch {
    return <ApiError />;
  }

  const notice = params.result ? RESULT_NOTICES[params.result] : undefined;
  const sampleWorkspace = workspaces.find((w) => w.kind === "trial_sample");
  // Signed-in member: only their companies' data sources — no Sample
  // Company trial card, no other companies' retail cards.
  const memberSlugs = new Set(
    workspaces.map((w) => w.company_slug).filter(Boolean)
  );
  const visibleConnectors =
    memberSlugs.size > 0
      ? connectors.filter(
          (c) =>
            c.id !== "sample_trial" &&
            (!c.id.startsWith("kaggle_") ||
              memberSlugs.has(c.id.replace("kaggle_", "")))
        )
      : connectors;

  return (
    <Shell workspaces={workspaces} active={active} activeNav="connections">
      <PageHead
        title="Connections"
        sub="Connect ad accounts and sales data. LiftLoop reads spend only — never platform-claimed conversions."
      />

      {notice && (
        <div className={`notice notice-${notice.tone}`} role="status">
          {notice.text}
        </div>
      )}

      <div className="provider-grid">
        {visibleConnectors.map((c) => {
          const style = PROVIDER_STYLE[c.id] ?? { bg: "#334155", mark: c.name.charAt(0) };
          const pill = statusPill(c);
          const isSample = c.id === "sample_trial";
          return (
            <article key={c.id} className="provider-card">
              <div className="provider-top">
                <div className="provider-logo" style={{ background: style.bg }} aria-hidden>
                  {style.mark}
                </div>
                <div>
                  <div className="provider-name">
                    {c.name}
                    <span className={`badge badge-${pill.tone}`}>{pill.label}</span>
                  </div>
                  <div className="provider-desc">{c.provides}</div>
                </div>
              </div>

              <div className="provider-foot">
                {isSample && sampleWorkspace ? (
                  active.id === sampleWorkspace.id ? (
                    <span className="small muted">You’re viewing this workspace</span>
                  ) : (
                    <a className="btn btn-primary btn-sm" href={`/?workspace=${sampleWorkspace.id}`}>
                      Use trial data
                    </a>
                  )
                ) : c.status === "connected_live" && c.workspace ? (
                  <>
                    <span className="small muted">
                      {num(c.workspace.row_count)} rows synced
                    </span>
                    <span className="spacer" />
                    <a
                      className="btn btn-secondary btn-sm"
                      href={`/?workspace=${c.workspace.workspace_id}`}
                    >
                      Open workspace
                    </a>
                  </>
                ) : c.oauth ? (
                  <ConnectButton
                    connector={c}
                    apiUrl={API_URL}
                    label={`Connect ${c.name.replace(" Ads", "")}`}
                  />
                ) : (
                  <ConnectButton connector={c} apiUrl={API_URL} label="Connect" />
                )}
              </div>

              <details className="provider-details">
                <summary>Details</summary>
                <div className="provider-details-body">
                  <span>{c.detail}</span>
                  <span>
                    <strong>Next step:</strong> {c.next_step}
                  </span>
                  <span>
                    <strong>Limits:</strong> {c.known_limits}
                  </span>
                </div>
              </details>
            </article>
          );
        })}
      </div>
    </Shell>
  );
}
