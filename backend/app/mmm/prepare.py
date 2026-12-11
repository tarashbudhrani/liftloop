"""Prepare contract rows for the MMM: national weekly aggregation.

Day 3 v1 fits at national weekly grain (104 rows), not geo level: a
channel x state MCMC on this CPU box is the honest-next-step, per the
baseline brief. Aggregation rules are explicit and every exclusion is
counted in the preparation report — nothing is silently coerced:

- Total outcome per week = sum of `sales` over all rows that week.
  (Contract convention: row sales are the observed total allocated across
  channels, so summing recovers the company total the MMM must explain.
  The model re-derives the channel split from spend; it never reads the
  allocation as truth.)
- Channel spend per week = sum of `spend_usd` over states.
- Rows with null sales are excluded from the outcome sum and counted.
- Rows with negative sales (refund/corruption rows) are excluded from
  the outcome sum and counted — a negative cell is not a negative total.
- Rows with null spend are excluded from the spend sum and counted.
  A channel-week with no spend rows at all is treated as $0 spend
  (true for cold-start channels before launch) and the number of such
  absent cells is reported, because dropped rows look identical.
- Weeks with no usable outcome rows are dropped and counted.
- Refusals (NotFittableError): no spend anywhere (revenue-only source
  like GA4 — an MMM cannot separate channel effects without spend),
  fewer than 26 usable weeks, or non-positive total outcome.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable

from ..contract import ContractRow
from .engine import NotFittableError

MIN_WEEKS = 26


@dataclass
class PreparedData:
    weeks: list[date]  # continuous Mondays, ascending
    channels: list[str]  # channels with total spend > 0, sorted
    spend: dict[str, list[float]]  # channel -> weekly national spend
    outcome: list[float]  # weekly national total outcome
    outcome_metric: str
    report: dict


def prepare_national_weekly(rows: Iterable[ContractRow]) -> PreparedData:
    rows = list(rows)
    if not rows:
        raise NotFittableError("Workspace has no rows — nothing to fit.")

    outcome_metrics = sorted({r.outcome_metric for r in rows})
    spend_by: dict[tuple[date, str], float] = defaultdict(float)
    spend_cells: set[tuple[date, str]] = set()
    outcome_by_week: dict[date, float] = defaultdict(float)
    outcome_rows_by_week: dict[date, int] = defaultdict(int)
    channels_seen: set[str] = set()
    states_seen: set[str] = set()

    counts = {
        "rows_in": len(rows),
        "null_spend_rows_excluded": 0,
        "null_sales_rows_excluded": 0,
        "negative_sales_rows_excluded": 0,
        "negative_spend_rows_excluded": 0,
    }
    for r in rows:
        channels_seen.add(r.channel)
        states_seen.add(r.state)
        if r.spend_usd is None:
            counts["null_spend_rows_excluded"] += 1
        elif r.spend_usd < 0:
            counts["negative_spend_rows_excluded"] += 1
        else:
            spend_by[(r.week_start, r.channel)] += r.spend_usd
            spend_cells.add((r.week_start, r.channel))
        if r.sales is None:
            counts["null_sales_rows_excluded"] += 1
        elif r.sales < 0:
            counts["negative_sales_rows_excluded"] += 1
        else:
            outcome_by_week[r.week_start] += r.sales
            outcome_rows_by_week[r.week_start] += 1

    total_spend = sum(spend_by.values())
    if total_spend <= 0:
        raise NotFittableError(
            "This workspace carries no ad spend (revenue/outcome only), so "
            "an MMM cannot separate channel effects from baseline. Connect "
            "spend sources (Meta/Google/TikTok) alongside the outcome data "
            "to make it fittable. No fit was faked."
        )

    channels = sorted(
        ch for ch in channels_seen if sum(v for (w, c), v in spend_by.items() if c == ch) > 0
    )
    dropped_channels = sorted(channels_seen - set(channels))

    usable_weeks = sorted(w for w in outcome_by_week if outcome_rows_by_week[w] > 0)
    if len(usable_weeks) < MIN_WEEKS:
        raise NotFittableError(
            f"Only {len(usable_weeks)} usable weeks of outcome data; an MMM "
            f"needs at least {MIN_WEEKS} to separate seasonality, trend and "
            "channel effects honestly. No fit was faked."
        )
    # Continuous Monday grid between first and last usable week; interior
    # weeks with no outcome rows are dropped from the fit and counted
    # (adstock across a dropped week is approximated — stated, not hidden).
    grid: list[date] = []
    w = usable_weeks[0]
    while w <= usable_weeks[-1]:
        grid.append(w)
        w += timedelta(weeks=1)
    dropped_weeks = [d for d in grid if d not in outcome_by_week]
    weeks = [d for d in grid if d in outcome_by_week]

    outcome = [round(outcome_by_week[d], 2) for d in weeks]
    if sum(outcome) <= 0:
        raise NotFittableError("Total outcome over the fit period is not positive.")

    spend: dict[str, list[float]] = {}
    absent_cells = 0
    for ch in channels:
        series = []
        for d in weeks:
            if (d, ch) in spend_cells:
                series.append(round(spend_by[(d, ch)], 2))
            else:
                series.append(0.0)
                absent_cells += 1
        spend[ch] = series

    report = {
        **counts,
        "grain": "national weekly (channel spend summed over states)",
        "weeks_in_fit": len(weeks),
        "week_range": [weeks[0].isoformat(), weeks[-1].isoformat()],
        "weeks_dropped_no_outcome": len(dropped_weeks),
        "states_aggregated": len(states_seen),
        "channels_in_fit": channels,
        "channels_dropped_no_spend": dropped_channels,
        "absent_channel_week_cells_treated_as_zero_spend": absent_cells,
        "outcome_metrics_seen": outcome_metrics,
        "rules": (
            "null/negative cells excluded and counted; absent channel-week "
            "= $0 spend (cold-start or dropped row — indistinguishable, "
            "counted above); outcome = sum of row sales (observed total)."
        ),
    }
    return PreparedData(
        weeks=weeks,
        channels=channels,
        spend=spend,
        outcome=outcome,
        outcome_metric=outcome_metrics[0] if len(outcome_metrics) == 1 else ",".join(outcome_metrics),
        report=report,
    )
