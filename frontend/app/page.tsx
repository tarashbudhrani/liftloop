/**
 * Trial Workspace screen (Day 1).
 *
 * Every number on this screen is fetched from the backend API, which computes
 * it from rows in the database. Nothing is hardcoded in the UI. The workspace
 * is SAMPLE data and is labelled as such in the banner, from the API payload.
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
  total_spend_usd: number;
  total_sales: number;
  week_count: number;
  state_count: number;
};

type Summary = {
  workspace: Workspace;
  channels: ChannelSummary[];
  quality: {
    row_count: number;
    week_range?: [string, string];
    week_count?: number;
    state_count?: number;
    validation: {
      is_valid: boolean;
      errors: { code: string; message: string }[];
      warnings: { code: string; message: string }[];
    };
  };
};

type Ga4Status = {
  configured: boolean;
  live_pull_available: boolean;
  detail: string;
  known_limits: string;
};

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`API ${path} returned ${res.status}`);
  return (await res.json()) as T;
}

const usd = (n: number) =>
  n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const num = (n: number) => n.toLocaleString("en-US", { maximumFractionDigits: 0 });

export default async function TrialWorkspacePage() {
  let summary: Summary;
  let ga4: Ga4Status | null = null;
  try {
    const { workspaces } = await fetchJson<{ workspaces: Workspace[] }>("/api/workspaces");
    const trial = workspaces.find((w) => w.kind === "trial_sample") ?? workspaces[0];
    if (!trial) throw new Error("No workspace returned by the API");
    summary = await fetchJson<Summary>(`/api/workspaces/${trial.id}/summary`);
    ga4 = await fetchJson<Ga4Status>("/api/connectors/ga4/status").catch(() => null);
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

  const { workspace, channels, quality } = summary;
  const totalSpend = channels.reduce((a, c) => a + c.total_spend_usd, 0);
  const totalSales = channels.reduce((a, c) => a + c.total_sales, 0);

  return (
    <>
      {workspace.is_sample && (
        <div className="sample-banner" role="note">
          <strong>SAMPLE DATA — trial workspace.</strong> {workspace.source_label}.
          Connect real ad accounts + sales data to switch this same workspace
          to live numbers; the screens and model do not change.
        </div>
      )}

      <h1>{workspace.name}</h1>
      <p className="muted">
        Weekly spend and signups by channel × state, served from the database
        through the API ({quality.row_count.toLocaleString()} contract rows
        {quality.week_range
          ? `, ${quality.week_range[0]} → ${quality.week_range[1]}`
          : ""}
        ).
      </p>

      <div className="kpis">
        <div className="kpi">
          <div className="label">Total spend (all channels)</div>
          <div className="value">{usd(totalSpend)}</div>
        </div>
        <div className="kpi">
          <div className="label">Total signups (attributed rows)</div>
          <div className="value">{num(totalSales)}</div>
        </div>
        <div className="kpi">
          <div className="label">Weeks × States</div>
          <div className="value">
            {quality.week_count ?? "—"} × {quality.state_count ?? "—"}
          </div>
        </div>
        <div className="kpi">
          <div className="label">Data validation</div>
          <div className={`value ${quality.validation.is_valid ? "ok" : "err"}`}>
            {quality.validation.is_valid ? "Valid" : "Errors"}
          </div>
        </div>
      </div>

      <section className="card" style={{ marginTop: "1.25rem" }}>
        <h2>Spend and signups by channel</h2>
        <table>
          <thead>
            <tr>
              <th>Channel</th>
              <th>Total spend</th>
              <th>Signups (rows)</th>
              <th>Weeks</th>
              <th>States</th>
            </tr>
          </thead>
          <tbody>
            {channels.map((c) => (
              <tr key={c.channel}>
                <td>{c.channel}</td>
                <td>{usd(c.total_spend_usd)}</td>
                <td>{num(c.total_sales)}</td>
                <td>{c.week_count}</td>
                <td>{c.state_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">
          These are raw totals from the contract table — not yet causal
          effects. The Bayesian MMM (Day 3–5) is what separates each
          channel&apos;s true contribution, with its doubt range.
        </p>
      </section>

      <section className="card">
        <h2>Data quality</h2>
        {quality.validation.errors.length === 0 &&
        quality.validation.warnings.length === 0 ? (
          <p className="ok">No validation errors or warnings on the stored rows.</p>
        ) : (
          <ul>
            {quality.validation.errors.map((i, idx) => (
              <li key={`e${idx}`} className="err">
                [{i.code}] {i.message}
              </li>
            ))}
            {quality.validation.warnings.map((i, idx) => (
              <li key={`w${idx}`}>[{i.code}] {i.message}</li>
            ))}
          </ul>
        )}
      </section>

      {ga4 && (
        <section className="card">
          <h2>GA4 BigQuery connector (real-data feed)</h2>
          <p>
            Status:{" "}
            <strong>{ga4.live_pull_available ? "Live pull available" : "Pending credentials"}</strong>
          </p>
          <p className="muted small">{ga4.detail}</p>
          <p className="muted small">Known limits: {ga4.known_limits}</p>
        </section>
      )}
    </>
  );
}
