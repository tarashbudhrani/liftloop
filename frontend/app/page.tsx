/**
 * Workspace screen (Day 2).
 *
 * Every number is fetched from the backend API, computed from rows in the
 * database — nothing hardcoded. Workspaces are switchable (?workspace=<id>):
 * the SAMPLE trial workspace and connected REAL workspaces (Day 2: the live
 * GA4 BigQuery pull) are strictly separate and labelled as such. The
 * "Connect your accounts" section shows honest per-connector status from
 * the API: connected only when real rows are stored, otherwise the pending
 * state and the human next step.
 */

const API_URL = process.env.AGENT_API_URL ?? "http://localhost:8000";

type Workspace = {
  id: number;
  name: string;
  kind: string;
  source_label: string;
  is_sample: boolean;
  row_count: number;
};

type ChannelSummary = {
  channel: string;
  total_spend_usd: number | null;
  total_sales: number | null;
  week_count: number;
  state_count: number;
};

type Issue = { code: string; message: string };

type Summary = {
  workspace: Workspace;
  channels: ChannelSummary[];
  quality: {
    row_count: number;
    week_range?: [string, string];
    week_count?: number;
    state_count?: number;
    outcome_metrics?: string[];
    rows_with_spend?: number;
    rows_with_sales?: number;
    validation: { is_valid: boolean; errors: Issue[]; warnings: Issue[] };
  };
  latest_pull: {
    connector: string;
    pulled_at: string;
    stats: Record<string, number>;
  } | null;
};

type Connector = {
  id: string;
  name: string;
  provides: string;
  status: string;
  configured: boolean;
  detail: string;
  next_step: string;
  known_limits: string;
  workspace: { workspace_id: number; workspace_name: string; row_count: number } | null;
};

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`API ${path} returned ${res.status}`);
  return (await res.json()) as T;
}

const usd = (n: number) =>
  n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const num = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 0 });

const STATUS_LABEL: Record<string, string> = {
  trial: "Trial (sample)",
  connected_live: "Connected — live data stored",
  configured_not_pulled: "Configured — not pulled yet",
  pending_credentials: "Pending credentials",
  pending_app_review: "Pending app + App Review",
  pending_developer_token: "Pending developer token",
};

function issueCounts(issues: Issue[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const i of issues) counts.set(i.code, (counts.get(i.code) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]);
}

export default async function WorkspacePage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  const { workspace: workspaceParam } = await searchParams;
  let workspaces: Workspace[];
  let summary: Summary;
  let connectors: Connector[] = [];
  try {
    workspaces = (await fetchJson<{ workspaces: Workspace[] }>("/api/workspaces")).workspaces;
    const requested = workspaces.find((w) => String(w.id) === workspaceParam);
    const active =
      requested ?? workspaces.find((w) => w.kind === "trial_sample") ?? workspaces[0];
    if (!active) throw new Error("No workspace returned by the API");
    summary = await fetchJson<Summary>(`/api/workspaces/${active.id}/summary`);
    connectors = (await fetchJson<{ connectors: Connector[] }>("/api/connectors").catch(
      () => ({ connectors: [] as Connector[] })
    )).connectors;
  } catch (e) {
    return (
      <div className="error-box">
        <h2>Backend API unreachable</h2>
        <p>
          This screen renders only data served by the backend — nothing is
          hardcoded, so with the API down there is nothing honest to show.
        </p>
        <p className="small">
          Start it with <code>uvicorn app.main:app --port 8000</code> from{" "}
          <code>backend/</code>, then reload. Error:{" "}
          {e instanceof Error ? e.message : String(e)}
        </p>
      </div>
    );
  }

  const { workspace, channels, quality, latest_pull } = summary;
  const hasSpend = channels.some((c) => c.total_spend_usd !== null);
  const hasSales = channels.some((c) => c.total_sales !== null);
  const totalSpend = channels.reduce((a, c) => a + (c.total_spend_usd ?? 0), 0);
  const totalSales = channels.reduce((a, c) => a + (c.total_sales ?? 0), 0);
  const outcome = quality.outcome_metrics?.join(", ") ?? "signups";
  const warnings = quality.validation.warnings;
  const errors = quality.validation.errors;

  return (
    <>
      <nav className="workspace-tabs" aria-label="Workspaces">
        {workspaces.map((w) => (
          <a
            key={w.id}
            href={`/?workspace=${w.id}`}
            className={w.id === workspace.id ? "ws-tab ws-tab-active" : "ws-tab"}
          >
            {w.name}{" "}
            <span className={w.is_sample ? "badge badge-sample" : "badge badge-real"}>
              {w.kind === "simulated" ? "SIMULATED" : w.is_sample ? "SAMPLE" : "REAL"}
            </span>
          </a>
        ))}
      </nav>

      {workspace.kind === "simulated" ? (
        <div className="sample-banner" role="note">
          <strong>SIMULATED DATA — realistic messy test data, not a real
          company.</strong> {workspace.source_label}. Generated with known
          ground truth (kept outside the app) so system behaviour can be
          tested against realistic mess: missing weeks, nulls, refunds,
          collinear channels, inflated platform claims.
        </div>
      ) : workspace.is_sample ? (
        <div className="sample-banner" role="note">
          <strong>SAMPLE DATA — trial workspace.</strong> {workspace.source_label}.
          Connect real ad accounts + sales data to switch to live numbers; the
          screens and model do not change.
        </div>
      ) : (
        <div className="real-banner" role="note">
          <strong>REAL DATA — connected workspace.</strong> {workspace.source_label}.
          {latest_pull && (
            <>
              {" "}
              Last pull {latest_pull.pulled_at} via {latest_pull.connector}
              {latest_pull.stats.skipped_null_revenue_rows !== undefined &&
                `; ${latest_pull.stats.skipped_null_revenue_rows} null-revenue daily rows skipped and counted, never faked as zero`}
              .
            </>
          )}
        </div>
      )}

      <h1>{workspace.name}</h1>
      <p className="muted">
        Weekly contract rows (week × channel × state) served from the database
        through the API ({quality.row_count.toLocaleString()} rows
        {quality.week_range ? `, ${quality.week_range[0]} → ${quality.week_range[1]}` : ""}
        ; outcome metric: {outcome}).
      </p>

      <div className="kpis">
        <div className="kpi">
          <div className="label">Total spend (all channels)</div>
          <div className="value">{hasSpend ? usd(totalSpend) : "—"}</div>
          {!hasSpend && <div className="small muted">no spend in this source</div>}
        </div>
        <div className="kpi">
          <div className="label">Total {outcome} (rows)</div>
          <div className="value">
            {hasSales ? (outcome === "revenue_usd" ? usd(totalSales) : num(totalSales)) : "—"}
          </div>
          {!hasSales && <div className="small muted">spend-only source</div>}
        </div>
        <div className="kpi">
          <div className="label">Weeks × States/regions</div>
          <div className="value">
            {quality.week_count ?? "—"} × {quality.state_count ?? "—"}
          </div>
        </div>
        <div className="kpi">
          <div className="label">Data validation</div>
          <div className={`value ${quality.validation.is_valid ? "ok" : "err"}`}>
            {quality.validation.is_valid ? "Valid" : "Errors"}
          </div>
          {warnings.length > 0 && (
            <div className="small muted">{warnings.length} warning(s), see below</div>
          )}
        </div>
      </div>

      <section className="card" style={{ marginTop: "1.25rem" }}>
        <h2>Totals by channel</h2>
        <table>
          <thead>
            <tr>
              <th>Channel</th>
              <th>Total spend</th>
              <th>{outcome} (rows)</th>
              <th>Weeks</th>
              <th>States/regions</th>
            </tr>
          </thead>
          <tbody>
            {channels.map((c) => (
              <tr key={c.channel}>
                <td>{c.channel}</td>
                <td>{c.total_spend_usd === null ? "—" : usd(c.total_spend_usd)}</td>
                <td>
                  {c.total_sales === null
                    ? "—"
                    : outcome === "revenue_usd"
                      ? usd(c.total_sales)
                      : num(c.total_sales)}
                </td>
                <td>{c.week_count}</td>
                <td>{c.state_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">
          Raw totals from the contract table — not yet causal effects. The
          Bayesian MMM (Day 3–5) separates each channel&apos;s true
          contribution, with its doubt range. A dash means the source does
          not carry that measure; it is never shown as a fake zero.
        </p>
      </section>

      <section className="card">
        <h2>Data quality</h2>
        {errors.length === 0 && warnings.length === 0 ? (
          <p className="ok">No validation errors or warnings on the stored rows.</p>
        ) : (
          <>
            {errors.length > 0 && (
              <ul>
                {errors.slice(0, 10).map((i, idx) => (
                  <li key={`e${idx}`} className="err">
                    [{i.code}] {i.message}
                  </li>
                ))}
              </ul>
            )}
            {warnings.length > 0 && (
              <>
                <p className="muted small">
                  {warnings.length} warning(s):{" "}
                  {issueCounts(warnings)
                    .map(([code, n]) => `${code} × ${n}`)
                    .join(", ")}
                  . First examples:
                </p>
                <ul>
                  {warnings.slice(0, 5).map((i, idx) => (
                    <li key={`w${idx}`}>[{i.code}] {i.message}</li>
                  ))}
                </ul>
              </>
            )}
          </>
        )}
      </section>

      <section className="card">
        <h2>Connect your accounts</h2>
        <p className="muted small">
          Honest status per source. A connector shows as connected only when
          real rows from it are stored; pending states name the exact human
          next step. Platform-claimed sales are never ingested — spend and
          the company&apos;s own sales only.
        </p>
        {connectors.map((c) => (
          <div key={c.id} className="connector">
            <div className="connector-head">
              <strong>{c.name}</strong>
              <span
                className={
                  c.status === "connected_live"
                    ? "badge badge-real"
                    : c.status === "trial"
                      ? "badge badge-sample"
                      : "badge badge-pending"
                }
              >
                {STATUS_LABEL[c.status] ?? c.status}
              </span>
            </div>
            <p className="muted small">Provides: {c.provides}. {c.detail}</p>
            <p className="small">Next step: {c.next_step}</p>
            <p className="muted small">Known limits: {c.known_limits}</p>
            {c.workspace && (
              <p className="small">
                <a href={`/?workspace=${c.workspace.workspace_id}`}>
                  Open workspace ({c.workspace.row_count.toLocaleString()} rows)
                </a>
              </p>
            )}
          </div>
        ))}
      </section>
    </>
  );
}
