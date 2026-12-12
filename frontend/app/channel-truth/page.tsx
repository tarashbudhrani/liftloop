import { ApiError, PageHead, Shell } from "../components/shell";
import {
  channelColor,
  channelLabel,
  compact,
  fetchJson,
  formatDate,
  formatLever,
  leverIsUsd,
  leverLabel,
  getWorkspaces,
  num,
  outcomeLabel,
  pickWorkspace,
  usd,
  workspaceBadge,
  type ChannelTruth,
} from "../lib/api";

// Backend cold starts + company summaries must fit inside the function
// budget; without this the platform kills the render mid-stream and
// the loading skeleton never resolves.
export const maxDuration = 60;


function RangeBar({
  low,
  median,
  high,
  max,
  color,
}: {
  low: number;
  median: number;
  high: number;
  max: number;
  color: string;
}) {
  const pct = (v: number) =>
    Math.min(100, Math.max(0, (v / Math.max(max, 1)) * 100));
  return (
    <div
      className="range-track"
      role="img"
      aria-label={`90% range ${num(low)} to ${num(high)}, median ${num(median)}`}
    >
      <div
        className="range-fill"
        style={{
          left: `${pct(low)}%`,
          width: `${Math.max(pct(high) - pct(low), 1)}%`,
          background: color,
        }}
      />
      <div
        className="range-median"
        style={{ left: `${pct(median)}%`, borderColor: color }}
      />
    </div>
  );
}

const VERDICT: Record<string, { label: string; tone: string }> = {
  converged: { label: "Converged", tone: "green" },
  warning: { label: "Check diagnostics", tone: "amber" },
  poor: { label: "Poor fit", tone: "red" },
};

export default async function ChannelTruthPage({
  searchParams,
}: {
  searchParams: Promise<{ workspace?: string }>;
}) {
  const { workspace: param } = await searchParams;
  let workspaces, truth: ChannelTruth, active;
  try {
    workspaces = await getWorkspaces();
    active = pickWorkspace(workspaces, param);
    if (!active) throw new Error("no workspace");
    truth = await fetchJson<ChannelTruth>(
      `/api/workspaces/${active.id}/channel-truth`
    );
  } catch {
    return <ApiError />;
  }

  const run = truth.status === "fitted" ? truth.run : null;
  const result = run?.result;
  const outcome = result
    ? (active.outcome_label ?? outcomeLabel(result.outcome_metric))
    : "Outcome";
  const lever = leverLabel(active);
  const maxRange = result
    ? Math.max(
        result.baseline.range_high,
        ...result.channels.map((c) => c.range_high)
      )
    : 1;
  const verdict = result
    ? (VERDICT[result.diagnostics.verdict] ?? {
        label: result.diagnostics.verdict,
        tone: "gray",
      })
    : null;

  return (
    <Shell workspaces={workspaces} active={active} activeNav="channel-truth">
      <PageHead
        title="Channel Truth"
        badge={workspaceBadge(active)}
        sub="Incremental effect by channel — what disappears if the channel turns off."
      />

      {!run || !result ? (
        <div className="empty">
          <div className="empty-icon">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
              <path d="M3 20h18M6 20v-6M11 20V9M16 20v-9M21 20V5" />
            </svg>
          </div>
          <h2>{truth.status === "not_fittable" ? "Not enough data to model yet" : "Model not fitted yet"}</h2>
          <p>
            {truth.status === "not_fittable"
              ? (truth.reason ??
                "This workspace has no lever data, so channel effects can’t be estimated yet.")
              : "The Bayesian MMM runs as a scheduled job. Results will appear here after the first fit."}
          </p>
          <p style={{ marginTop: 18 }}>
            <a className="btn btn-primary" href={`/connections?workspace=${active.id}`}>
              View connections
            </a>
          </p>
        </div>
      ) : (
        <>
          <div className="kpis">
            <div className="kpi">
              <div className="kpi-label">Total {outcome.toLowerCase()}</div>
              <div className="kpi-value">{compact(result.total_outcome)}</div>
              <div className="kpi-sub">
                {formatDate(result.week_start)} – {formatDate(result.week_end)}
              </div>
            </div>
            <div className="kpi">
              <div className="kpi-label">Baseline</div>
              <div className="kpi-value">
                {result.baseline.share_of_outcome_median !== null
                  ? `${Math.round(result.baseline.share_of_outcome_median * 100)}%`
                  : "—"}
              </div>
              <div className="kpi-sub">would happen without the lever</div>
            </div>
            <div className="kpi">
              <div className="kpi-label">Channels modelled</div>
              <div className="kpi-value">{result.channels.length}</div>
              <div className="kpi-sub">{result.week_count} weeks of history</div>
            </div>
            <div className="kpi">
              <div className="kpi-label">Model health</div>
              <div className="kpi-value" style={{ fontSize: 19, paddingTop: 5 }}>
                {verdict && (
                  <span className={`badge badge-${verdict.tone}`}>{verdict.label}</span>
                )}
              </div>
              <div className="kpi-sub">
                R-hat {result.diagnostics.max_r_hat?.toFixed(3) ?? "—"} · ESS{" "}
                {result.diagnostics.min_ess_bulk ?? "—"}
              </div>
            </div>
          </div>

          <section className="card">
            <div className="card-head">
              <div>
                <div className="card-title">Incremental {outcome.toLowerCase()} by channel</div>
                <div className="card-sub">
                  Dot = median estimate · bar = 90% credible range. Wider bar, more doubt.
                </div>
              </div>
              <span className="chip">Bayesian MMM</span>
            </div>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Channel</th>
                    <th>{lever}</th>
                    <th>Incremental {outcome.toLowerCase()}</th>
                    <th style={{ textAlign: "left" }}>90% range</th>
                    <th>Share</th>
                    <th>{leverIsUsd(active) ? `Cost / ${outcome.replace(/s$/, "").toLowerCase()}` : `${lever} / outcome`}</th>
                  </tr>
                </thead>
                <tbody>
                  {[...result.channels]
                    .sort((a, b) => b.estimate_median - a.estimate_median)
                    .map((c) => (
                      <tr key={c.channel}>
                        <td>
                          <span className="chan">
                            <span
                              className="chan-dot"
                              style={{ background: channelColor(c.channel) }}
                            />
                            {channelLabel(c.channel)}
                          </span>
                        </td>
                        <td>{formatLever(active, c.total_spend_usd)}</td>
                        <td>
                          <div className="cell-main">{num(c.estimate_median)}</div>
                          <div className="cell-sub">
                            {num(c.range_low)} – {num(c.range_high)}
                          </div>
                        </td>
                        <td className="range-cell">
                          <RangeBar
                            low={c.range_low}
                            median={c.estimate_median}
                            high={c.range_high}
                            max={maxRange}
                            color={channelColor(c.channel)}
                          />
                        </td>
                        <td>{Math.round(c.share_of_outcome_median * 100)}%</td>
                        <td>
                          {c.cost_per_outcome_median !== null
                            ? leverIsUsd(active)
                              ? usd(c.cost_per_outcome_median)
                              : c.cost_per_outcome_median.toFixed(2)
                            : "—"}
                        </td>
                      </tr>
                    ))}
                  <tr>
                    <td>
                      <span className="chan">
                        <span className="chan-dot" style={{ background: channelColor("baseline") }} />
                        Baseline
                      </span>
                      <div className="cell-sub" style={{ marginLeft: 18 }}>
                        organic, brand, word of mouth
                      </div>
                    </td>
                    <td>—</td>
                    <td>
                      <div className="cell-main">{num(result.baseline.estimate_median)}</div>
                      <div className="cell-sub">
                        {num(result.baseline.range_low)} – {num(result.baseline.range_high)}
                      </div>
                    </td>
                    <td className="range-cell">
                      <RangeBar
                        low={result.baseline.range_low}
                        median={result.baseline.estimate_median}
                        high={result.baseline.range_high}
                        max={maxRange}
                        color={channelColor("baseline")}
                      />
                    </td>
                    <td>
                      {result.baseline.share_of_outcome_median !== null
                        ? `${Math.round(result.baseline.share_of_outcome_median * 100)}%`
                        : "—"}
                    </td>
                    <td>—</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div className="range-axis" style={{ marginTop: 10 }}>
              <span>0</span>
              <span>{compact(maxRange)} {outcome.toLowerCase()}</span>
            </div>
          </section>

          <p className="tiny muted" style={{ margin: "2px 4px" }}>
            Fitted {formatDate(run.fitted_at)} · {Math.round(run.runtime_seconds)}s ·{" "}
            {result.engine} {result.engine_version}
            {(run.origin === "precomputed_demo_seed" ||
              run.origin === "precomputed_seed") &&
              " · pre-computed run, fitted offline on this data"}
            {result.diagnostics.divergences > 0 &&
              ` · ${result.diagnostics.divergences} divergences`}
          </p>
          {(result.diagnostics.notes.length > 0 || result.model_notes.length > 0) && (
            <details className="quality">
              <summary>Model notes</summary>
              <ul className="issue-list">
                {[...result.diagnostics.notes, ...result.model_notes].map((n, i) => (
                  <li key={i}>{n}</li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </Shell>
  );
}
