import { ApiError, PageHead, Shell } from "./components/shell";
import {
  channelColor,
  channelLabel,
  fetchJson,
  formatDate,
  formatLever,
  getWorkspaces,
  leverIsUsd,
  leverLabel,
  issueCounts,
  num,
  outcomeLabel,
  pickWorkspace,
  usd,
  workspaceBadge,
  workspaceDisplayName,
  type Summary,
} from "./lib/api";

// Backend cold starts + company summaries must fit inside the function
// budget; without this the platform kills the render mid-stream and
// the loading skeleton never resolves.
export const maxDuration = 60;


export default async function OverviewPage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  const { workspace: param } = await searchParams;
  let workspaces, summary: Summary;
  try {
    workspaces = await getWorkspaces();
    const active = pickWorkspace(workspaces, param);
    if (!active) throw new Error("no workspace");
    summary = await fetchJson<Summary>(`/api/workspaces/${active.id}/summary`);
  } catch {
    return <ApiError />;
  }

  const { workspace, channels, quality, latest_pull } = summary;
  const hasSpend = channels.some((c) => c.total_spend_usd !== null);
  const hasSales = channels.some((c) => c.total_sales !== null);
  const totalSpend = channels.reduce((a, c) => a + (c.total_spend_usd ?? 0), 0);
  const totalSales = channels.reduce((a, c) => a + (c.total_sales ?? 0), 0);
  const outcome =
    workspace.outcome_label ??
    outcomeLabel(quality.outcome_metrics?.[0] ?? "signups");
  const lever = leverLabel(workspace);
  const leverUsd = leverIsUsd(workspace);
  const isRevenue = quality.outcome_metrics?.[0] === "revenue_usd";
  const errors = quality.validation.errors;
  const warnings = quality.validation.warnings;
  const maxSpend = Math.max(...channels.map((c) => c.total_spend_usd ?? 0), 1);

  return (
    <Shell workspaces={workspaces} active={workspace} activeNav="overview">
      <PageHead
        title={workspaceDisplayName(workspace)}
        badge={workspaceBadge(workspace)}
        sub={
          quality.week_range
            ? `${formatDate(quality.week_range[0])} – ${formatDate(quality.week_range[1])} · ${quality.week_count ?? "—"} weeks · ${quality.state_count ?? "—"} states`
            : undefined
        }
        actions={
          <a className="btn btn-primary" href={`/channel-truth?workspace=${workspace.id}`}>
            View Channel Truth
          </a>
        }
      />

      <div className="kpis">
        <div className="kpi">
          <div className="kpi-label">Total {lever.toLowerCase()}</div>
          <div className="kpi-value">{hasSpend ? formatLever(workspace, totalSpend) : "—"}</div>
          <div className="kpi-sub">{channels.length} channels</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">{outcome}</div>
          <div className="kpi-value">
            {hasSales ? (isRevenue ? usd(totalSales) : num(totalSales)) : "—"}
          </div>
          <div className="kpi-sub">from your own sales data</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">
            {leverUsd
              ? `Blended cost / ${outcome.replace(/s$/, "").toLowerCase()}`
              : `${outcome} per 1,000 ${lever.toLowerCase()}`}
          </div>
          <div className="kpi-value">
            {hasSpend && hasSales && totalSales > 0 && leverUsd && !isRevenue
              ? usd(totalSpend / totalSales)
              : hasSpend && hasSales && totalSales > 0 && leverUsd
                ? `${(totalSales / totalSpend).toFixed(2)}×`
                : hasSpend && hasSales && totalSpend > 0
                  ? num((totalSales / totalSpend) * 1000)
                  : "—"}
          </div>
          <div className="kpi-sub">{isRevenue ? "revenue per $1 spend" : "before incrementality"}</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Data quality</div>
          <div className="kpi-value">
            {errors.length === 0 ? "Clean" : `${errors.length} errors`}
          </div>
          <div className="kpi-sub">
            {warnings.length} warnings · {num(quality.row_count)} rows
            {latest_pull ? ` · synced ${formatDate(latest_pull.pulled_at)}` : ""}
          </div>
        </div>
      </div>

      <section className="card">
        <div className="card-head">
          <div>
            <div className="card-title">Channels</div>
            <div className="card-sub">
              {lever} and {outcome.toLowerCase()} by channel. Causal effects live in Channel Truth.
            </div>
          </div>
          <div className="chip-row">
            {errors.length > 0 && (
              <span className="chip chip-red">{errors.length} data errors</span>
            )}
            {warnings.length > 0 ? (
              <span className="chip chip-amber">{warnings.length} warnings</span>
            ) : (
              errors.length === 0 && <span className="chip chip-green">All checks passed</span>
            )}
          </div>
        </div>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Channel</th>
                <th>{lever}</th>
                <th>Share of lever</th>
                <th>{outcome}</th>
                <th>States</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((c) => (
                <tr key={c.channel}>
                  <td>
                    <span className="chan">
                      <span className="chan-dot" style={{ background: channelColor(c.channel) }} />
                      {channelLabel(c.channel)}
                    </span>
                  </td>
                  <td className="cell-main">
                    {c.total_spend_usd === null ? "—" : formatLever(workspace, c.total_spend_usd)}
                  </td>
                  <td style={{ minWidth: 140 }}>
                    {c.total_spend_usd !== null && hasSpend ? (
                      <>
                        <span className="num">
                          {Math.round((c.total_spend_usd / totalSpend) * 100)}%
                        </span>
                        <div className="share-bar">
                          <div
                            className="share-fill"
                            style={{
                              width: `${(c.total_spend_usd / maxSpend) * 100}%`,
                              background: channelColor(c.channel),
                            }}
                          />
                        </div>
                      </>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>
                    {c.total_sales === null
                      ? "—"
                      : isRevenue
                        ? usd(c.total_sales)
                        : num(c.total_sales)}
                  </td>
                  <td>{c.state_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {(errors.length > 0 || warnings.length > 0) && (
          <details className="quality">
            <summary>Data quality details</summary>
            {errors.length > 0 && (
              <ul className="issue-list">
                {errors.slice(0, 8).map((i, idx) => (
                  <li key={idx}>
                    <code>{i.code}</code> {i.message}
                  </li>
                ))}
              </ul>
            )}
            {warnings.length > 0 && (
              <>
                <p className="small muted" style={{ margin: "10px 0 0" }}>
                  {issueCounts(warnings)
                    .map(([code, n]) => `${code} × ${n}`)
                    .join(" · ")}
                </p>
                <ul className="issue-list">
                  {warnings.slice(0, 5).map((i, idx) => (
                    <li key={idx}>
                      <code>{i.code}</code> {i.message}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </details>
        )}
      </section>

      <div className="hero-strip">
        <div>
          <div className="hero-title">Which channels actually cause {outcome.toLowerCase()}?</div>
          <div className="hero-sub">
            Channel Truth separates each channel’s incremental effect — with the doubt range printed.
          </div>
        </div>
        <a className="btn" href={`/channel-truth?workspace=${workspace.id}`}>
          Open Channel Truth
        </a>
      </div>
    </Shell>
  );
}
