"""Sample-company trial workspace data. SAMPLE — labelled everywhere.

Realistic scale (2 years weekly, 5 channels x 12 states) generated from a
known recipe — baseline + seasonality + per-channel effects with adstock
(carry-over) and saturation — so later steps can validate the MMM and the
test designer against ground truth. The ground truth is stored separately
and is never served as if it were observed data.

Deterministic (fixed seed): the same sample company on every run, so tests
and demos are reproducible.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

from .contract import ContractRow

SAMPLE_SOURCE = "sample_company_trial"
SAMPLE_SEED = 42
SAMPLE_WEEKS = 104
SAMPLE_START = date(2024, 1, 1)  # a Monday

# state -> baseline weekly signups at seasonality = 1.0
_STATE_BASELINE: dict[str, float] = {
    "CA": 4200, "TX": 3600, "NY": 3300, "FL": 2900, "IL": 2100, "PA": 2000,
    "OH": 1850, "GA": 1750, "NC": 1650, "MI": 1550, "WA": 1450, "AZ": 1300,
}

# channel -> generative parameters. `strength` scales the saturated response;
# `adstock` is the weekly carry-over fraction; `half_sat_usd` is the weekly
# spend (per state) at which the channel reaches half its maximum effect.
_CHANNEL_PARAMS: dict[str, dict[str, float]] = {
    "meta":          {"base_spend": 26000, "strength": 0.55, "adstock": 0.35, "half_sat_usd": 30000},
    "google_search": {"base_spend": 21000, "strength": 0.42, "adstock": 0.10, "half_sat_usd": 22000},
    "tiktok":        {"base_spend": 12000, "strength": 0.16, "adstock": 0.25, "half_sat_usd": 18000},
    "podcast":       {"base_spend": 7000,  "strength": 0.34, "adstock": 0.65, "half_sat_usd": 9000},
    "email":         {"base_spend": 2500,  "strength": 0.22, "adstock": 0.05, "half_sat_usd": 4000},
}


def _seasonality(week_index: int) -> float:
    # Annual cycle peaking in late November (holiday), trough in February.
    return 1.0 + 0.18 * math.sin(2 * math.pi * (week_index - 40) / 52.0)


def generate_sample_rows() -> tuple[list[ContractRow], dict]:
    """Return (contract rows, ground truth). Rows are labelled is_sample=True."""
    rng = random.Random(SAMPLE_SEED)
    states = sorted(_STATE_BASELINE)
    channels = sorted(_CHANNEL_PARAMS)

    # Spend paths per channel x state, with deliberate variation (budget
    # pulses and one podcast pause) so effects are identifiable in principle.
    spend: dict[tuple[str, str], list[float]] = {}
    for ch in channels:
        p = _CHANNEL_PARAMS[ch]
        for st in states:
            scale = _STATE_BASELINE[st] / 2500.0
            path = []
            for w in range(SAMPLE_WEEKS):
                level = p["base_spend"] * scale
                phase = (channels.index(ch) * 3 + states.index(st)) % 7
                level *= 1.0 + 0.25 * math.sin(2 * math.pi * w / 26.0 + phase)
                if ch == "tiktok" and w >= 70:
                    level *= 1.8  # budget ramp late in the series
                if ch == "podcast" and 58 <= w < 62:
                    level = 0.0  # host break: a natural experiment in the data
                level *= rng.uniform(0.85, 1.15)
                path.append(round(max(level, 0.0), 2))
            spend[(ch, st)] = path

    # True channel contributions with adstock + saturation.
    contribution: dict[tuple[str, str], list[float]] = {}
    for ch in channels:
        p = _CHANNEL_PARAMS[ch]
        for st in states:
            carry = 0.0
            vals = []
            for w in range(SAMPLE_WEEKS):
                carry = spend[(ch, st)][w] + p["adstock"] * carry
                saturated = carry / (carry + p["half_sat_usd"]) if carry > 0 else 0.0
                vals.append(p["strength"] * _STATE_BASELINE[st] * saturated)
            contribution[(ch, st)] = vals

    rows: list[ContractRow] = []
    true_totals: dict[str, float] = {ch: 0.0 for ch in channels}
    baseline_total = 0.0
    sales_total = 0.0
    for w in range(SAMPLE_WEEKS):
        week = SAMPLE_START + timedelta(weeks=w)
        season = _seasonality(w)
        for st in states:
            baseline = _STATE_BASELINE[st] * season
            baseline_total += baseline
            channel_sales = {ch: contribution[(ch, st)][w] for ch in channels}
            total = baseline + sum(channel_sales.values())
            total *= rng.uniform(0.96, 1.04)  # observation noise on the total
            sales_total += total
            # Attribute the observed total across channels proportionally to
            # their true contributions for the contract table; the MMM later
            # must re-derive this split from spend + totals, not read it off.
            denom = sum(channel_sales.values()) or 1.0
            for ch in channels:
                true_totals[ch] += channel_sales[ch]
                rows.append(
                    ContractRow(
                        week_start=week,
                        channel=ch,
                        state=st,
                        spend_usd=spend[(ch, st)][w],
                        sales=round(total * channel_sales[ch] / denom, 2)
                        if denom else 0.0,
                        outcome_metric="signups",
                        source=SAMPLE_SOURCE,
                        is_sample=True,
                    )
                )

    ground_truth = {
        "label": "SAMPLE ground truth — known generative recipe, not observed data",
        "seed": SAMPLE_SEED,
        "weeks": SAMPLE_WEEKS,
        "start": SAMPLE_START.isoformat(),
        "states": states,
        "channel_params": _CHANNEL_PARAMS,
        "true_total_contribution_signups": {k: round(v, 1) for k, v in true_totals.items()},
        "true_avg_weekly_contribution_signups": {
            k: round(v / SAMPLE_WEEKS, 1) for k, v in true_totals.items()
        },
        "true_baseline_total_signups": round(baseline_total, 1),
        "observed_total_signups": round(sales_total, 1),
        "notes": (
            "TikTok is deliberately weak (strength 0.16) relative to its spend "
            "ramp from week 70 — the doubtful channel a watcher should flag. "
            "Podcast is strong with long carry-over and a 4-week pause at "
            "weeks 58-61."
        ),
    }
    return rows, ground_truth
