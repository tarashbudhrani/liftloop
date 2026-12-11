/**
 * Cold-start tolerant fetch for idempotent GETs.
 *
 * The backend runs on Render's free tier: after ~15 idle minutes it
 * sleeps, and the first request takes ~50s while it wakes — during
 * which the connection may hang, reset, or answer 502/503/504 from
 * the gateway. A plain fetch surfaces that as an instant error page.
 *
 * This helper waits it out instead: each attempt gets a generous
 * timeout, network/timeout/gateway failures retry with exponential
 * backoff, and the whole sequence is bounded by an overall deadline
 * (~90s by default) so a genuinely down backend still errors —
 * just after honestly trying, not immediately.
 *
 * Only GET/HEAD are retried. Anything else (POST invites, loads)
 * gets a single attempt with the per-attempt timeout, since
 * retrying a non-idempotent request could double-apply it.
 */

export type ColdStartOptions = {
  /** Overall budget across all attempts + backoff. Default 90s. */
  deadlineMs?: number;
  /** Per-attempt timeout. Default 30s. */
  attemptTimeoutMs?: number;
  /** First backoff delay; doubles each retry. Default 1.5s. */
  initialBackoffMs?: number;
};

const RETRYABLE_STATUSES = new Set([502, 503, 504]);

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function fetchWithColdStartRetry(
  url: string,
  init: RequestInit = {},
  options: ColdStartOptions = {}
): Promise<Response> {
  const deadlineMs = options.deadlineMs ?? 90_000;
  const attemptTimeoutMs = options.attemptTimeoutMs ?? 30_000;
  let backoffMs = options.initialBackoffMs ?? 1_500;

  const method = (init.method ?? "GET").toUpperCase();
  const idempotent = method === "GET" || method === "HEAD";

  const startedAt = Date.now();
  const remaining = () => deadlineMs - (Date.now() - startedAt);

  let lastError: unknown;
  for (;;) {
    const budget = remaining();
    if (budget <= 0) break;
    try {
      const res = await fetch(url, {
        ...init,
        signal: AbortSignal.timeout(Math.min(attemptTimeoutMs, budget)),
      });
      if (!idempotent || !RETRYABLE_STATUSES.has(res.status)) return res;
      // Gateway says the backend is still waking. If no budget is
      // left for another attempt, hand this response to the caller
      // so it can report the real status.
      if (remaining() <= backoffMs) return res;
      lastError = new Error(`API returned ${res.status} (backend waking)`);
    } catch (err) {
      // Network reset / per-attempt timeout while the backend wakes.
      lastError = err;
      if (!idempotent) throw err;
      if (remaining() <= backoffMs) break;
    }
    await sleep(Math.min(backoffMs, Math.max(remaining(), 0)));
    backoffMs = Math.min(backoffMs * 2, 10_000);
  }
  throw lastError instanceof Error
    ? lastError
    : new Error("API unreachable after cold-start retries");
}
