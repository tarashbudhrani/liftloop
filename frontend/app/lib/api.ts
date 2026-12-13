/**
 * LiftLoop API client (server-side). Every number in the UI comes from
 * these endpoints — nothing is hardcoded.
 */

import { fetchWithColdStartRetry } from "./retry-fetch";

export const API_URL = process.env.AGENT_API_URL ?? "http://localhost:8000";

/**
 * Overall cold-start budget for one API call. Must stay well inside
 * the pages' maxDuration (60s): a deadline longer than the function
 * budget means the platform kills the render mid-stream and the
 * loading skeleton never resolves to data or error. 45s covers a
 * free-tier wake plus retries; a keep-warm ping normally prevents
 * sleep entirely. Override with AGENT_API_DEADLINE_MS.
 */
const API_DEADLINE_MS = Number(process.env.AGENT_API_DEADLINE_MS) || 45_000;

export type Workspace = {
  id: number;
  name: string;
  kind: string;
  source_label: string;
  is_sample: boolean;
  row_count: number;
  /** Phase 2 company binding (favorita|walmart|rossmann); null = demo. */
  company_slug: string | null;
  /** Honest lever naming: retail levers are not ad spend. */
  lever_label: string | null;
  lever_unit: string | null;
  outcome_label: string | null;
};

export type ChannelSummary = {
  channel: string;
  total_spend_usd: number | null;
  total_sales: number | null;
  week_count: number;
  state_count: number;
};

export type Issue = { code: string; message: string };

export type Summary = {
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

export type ChannelEstimate = {
  channel: string;
  total_spend_usd: number;
  estimate_median: number;
  range_low: number;
  range_high: number;
  share_of_outcome_median: number;
  cost_per_outcome_median: number | null;
  relative_range_width: number | null;
};

export type ChannelTruth = {
  status: "fitted" | "not_fitted" | "not_fittable";
  reason?: string;
  run: {
    run_id: number;
    fitted_at: string;
    runtime_seconds: number;
    origin?: string;
    result: {
      engine: string;
      engine_version: string;
      outcome_metric: string;
      week_start: string;
      week_end: string;
      week_count: number;
      total_outcome: number;
      baseline: {
        estimate_median: number;
        range_low: number;
        range_high: number;
        share_of_outcome_median: number | null;
      };
      channels: ChannelEstimate[];
      diagnostics: {
        max_r_hat: number | null;
        min_ess_bulk: number | null;
        divergences: number;
        verdict: string;
        notes: string[];
      };
      preparation: Record<string, unknown>;
      model_notes: string[];
    };
  } | null;
};

export type ConnectorOAuth = {
  provider: string;
  start_path: string;
  configured: boolean;
  missing_env: string[];
  authorized: boolean;
} | null;

export type Connector = {
  id: string;
  name: string;
  provides: string;
  status: string;
  configured: boolean;
  detail: string;
  next_step: string;
  known_limits: string;
  workspace: { workspace_id: number; workspace_name: string; row_count: number } | null;
  oauth: ConnectorOAuth;
};

export async function fetchJson<T>(path: string): Promise<T> {
  // Forward the signed-in user's Supabase access token (mirrored to a
  // cookie by the auth component) so the backend can scope company
  // workspaces to members. Absent token = public demo workspaces only.
  let token: string | undefined;
  try {
    const { cookies } = await import("next/headers");
    token = (await cookies()).get("liftloop_access_token")?.value;
  } catch {
    token = undefined;
  }
  const res = await fetchWithColdStartRetry(
    `${API_URL}${path}`,
    {
      cache: "no-store",
      headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    },
    { deadlineMs: API_DEADLINE_MS }
  );
  if (!res.ok) throw new Error(`API ${path} returned ${res.status}`);
  return (await res.json()) as T;
}

export async function getWorkspaces(): Promise<Workspace[]> {
  return (await fetchJson<{ workspaces: Workspace[] }>("/api/workspaces")).workspaces;
}

/**
 * Workspaces + the active workspace's detail, fetched in parallel.
 *
 * Nav links always carry ?workspace=<id>, so when a param is present
 * the detail fetch starts immediately alongside the workspaces fetch
 * instead of waiting for it — halving the sequential backend round
 * trips (each of which re-verifies the token) in a signed-in render.
 * If the param turns out stale (member opening a trial/simulated id,
 * which the backend 404s), we fall back to fetching the picked
 * workspace's detail. No param: sequential, but the backend caches
 * memberships so the second call is cheap.
 */
export async function loadWorkspaceDetail<T>(
  param: string | undefined,
  pathFor: (workspaceId: number) => string
): Promise<{ workspaces: Workspace[]; active: Workspace; detail: T }> {
  const workspacesPromise = getWorkspaces();
  const speculative =
    param && /^\d+$/.test(param)
      ? fetchJson<T>(pathFor(Number(param))).catch(() => null)
      : null;
  const workspaces = await workspacesPromise;
  const active = pickWorkspace(workspaces, param);
  if (!active) throw new Error("no workspace");
  let detail =
    speculative && String(active.id) === param ? await speculative : null;
  if (detail === null) detail = await fetchJson<T>(pathFor(active.id));
  return { workspaces, active, detail };
}

/**
 * Workspaces shown in the switcher. The backend already scopes the
 * list (members get only their companies; visitors only demo), but
 * filter here too so Sample/Simulated can never render in a member's
 * switcher even if a stale/mixed list slips through.
 */
export function switcherWorkspaces(workspaces: Workspace[]): Workspace[] {
  const companies = workspaces.filter((w) => w.company_slug);
  return companies.length > 0 ? companies : workspaces;
}

export function pickWorkspace(
  workspaces: Workspace[],
  param?: string
): Workspace | undefined {
  const companies = workspaces.filter((w) => w.company_slug);
  if (companies.length > 0) {
    // Signed-in member: default to their first company (Favorita for
    // Tarash, Rossmann for Meet) with no ?workspace= needed. A stale
    // param pointing at trial/simulated is ignored, never shown.
    return companies.find((w) => String(w.id) === param) ?? companies[0];
  }
  // Signed-out visitor: trial default, simulated available.
  return (
    workspaces.find((w) => String(w.id) === param) ??
    workspaces.find((w) => w.kind === "trial_sample") ??
    workspaces[0]
  );
}

/* ---------- display helpers ---------- */

export const usd = (n: number) =>
  n.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });

export const num = (n: number) =>
  n.toLocaleString("en-US", { maximumFractionDigits: 0 });

export const compact = (n: number) =>
  n.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });

export function workspaceBadge(w: Workspace): { label: string; tone: string } {
  if (w.kind === "simulated") return { label: "Simulated", tone: "violet" };
  if (w.kind === "trial_sample") return { label: "Trial", tone: "amber" };
  if (w.is_sample) return { label: "Sample", tone: "amber" };
  return { label: "Live", tone: "green" };
}

/** Lever display: retail promotion/price levers are never shown as $. */
export function leverLabel(w: Workspace): string {
  return w.lever_label ?? "Spend";
}

export function leverIsUsd(w: Workspace): boolean {
  return !w.lever_unit || w.lever_unit === "usd_estimate";
}

export function formatLever(w: Workspace, n: number): string {
  return leverIsUsd(w) ? usd(n) : num(n);
}

export function workspaceDisplayName(w: Workspace): string {
  return w.name
    .replace(/\s*\((trial|SIMULATED|connected)\)\s*/gi, "")
    .replace(/^GA4 Merchandise Store$/i, "Google Merchandise Store")
    .trim();
}

const CHANNEL_LABELS: Record<string, string> = {
  meta: "Meta",
  google_search: "Google Search",
  google: "Google Ads",
  podcast: "Podcast",
  email: "Email",
  tiktok: "TikTok",
  affiliate: "Affiliate",
  organic_search: "Organic Search",
  direct: "Direct",
  referral: "Referral",
  baseline: "Baseline",
};

export function channelLabel(channel: string): string {
  if (CHANNEL_LABELS[channel]) return CHANNEL_LABELS[channel];
  if (channel.startsWith("unmapped")) return "Other / unattributed";
  return channel
    .split("_")
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
    .join(" ");
}

const CHANNEL_COLORS: Record<string, string> = {
  meta: "#1877f2",
  google_search: "#ea4335",
  google: "#ea4335",
  podcast: "#8b5cf6",
  email: "#0ea5e9",
  tiktok: "#111827",
  affiliate: "#f59e0b",
  organic_search: "#10b981",
  direct: "#64748b",
  referral: "#ec4899",
  baseline: "#94a3b8",
};

export function channelColor(channel: string): string {
  return CHANNEL_COLORS[channel] ?? "#6366f1";
}

export function outcomeLabel(metric: string): string {
  if (metric === "revenue_usd") return "Revenue";
  if (metric === "signups") return "Signups";
  if (metric === "units_sold") return "Unit sales";
  if (metric === "sales_eur") return "Sales (EUR)";
  return metric
    .split("_")
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1))
    .join(" ");
}

export function formatDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function issueCounts(issues: Issue[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const i of issues) counts.set(i.code, (counts.get(i.code) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]);
}
