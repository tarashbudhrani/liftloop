#!/usr/bin/env python3
"""Generate REAL-WORLD-LOOKING (simulated, messy) marketing data for testing.

SIMULATED-REALISTIC — this is NOT real company data. It is a test fixture:
data generated from a known ground-truth recipe, then corrupted the way real
marketing data actually arrives, so we can test how the system copes with
mess instead of only with perfect data. Every output file and every row is
labelled SIMULATED-REALISTIC. Ground truth is written to a separate JSON and
is never mixed into the data files.

True recipe (what a future model must recover, not read off):
  sales(state, week) = baseline(state) * trend * seasonality(holiday spikes)
                       + sum over channels of true contribution
  true contribution  = strength * baseline(state) * saturation(adstock(spend))
  - adstock: geometric carry-over per channel (podcast is long, 0.70/week)
  - saturation: Hill curve carry / (carry + half_sat_usd)
  - tiktok is deliberately WEAK; podcast is strong but delayed, with a
    4-week pause (host break) late in the series
  - affiliate is a COLD-START channel: it appears mid-period (week 60)
  - meta and google_search spend are COLLINEAR: both ramp on the same
    holiday factor and share a weekly budget shock, so naive models
    struggle to separate them (that is the point)

Realistic noise / shocks on observed sales:
  - multiplicative lognormal noise, occasional weekly shocks
  - one viral outlier week (spike in CA/TX/NY)
  - a competitor-launch dip for several weeks in FL/GA/NC

Messiness (raw output = "as a client would send it"; each feature toggleable):
  - missing weeks for some channel x state cells
  - duplicate rows
  - null spend / null sales cells
  - a few negative refund rows (negative sales)
  - channel-name variants ("Meta", "meta_ads", "Facebook", ...)
  - state-name variants ("California", "CA", "Calif.", ...)
  - inconsistent date formats (2025-01-06, 01/06/2025, 06-Jan-2025, ...)
  - platform-claimed conversions, inflated 1.5-3x vs the true effect,
    in a column explicitly named ..._claimed_not_truth

Outputs (default: both):
  --raw    messy CSV as a client would send it (variants, dupes, nulls, ...)
  --clean  canonical contract-shaped CSV (week_start Monday ISO, canonical
           channel/state, duplicates removed+counted) — but NOT sanitised:
           missing weeks, null cells and negative refund rows remain, so
           contract validation still has real mess to catch.
  ground_truth.json is always written separately.

Sales allocation note (honest limitation, same convention as the sample
trial workspace): the contract table carries sales per channel row, so the
observed state-week total is allocated across channels proportionally to
their true contributions with per-row noise. A future MMM must re-derive
channel effects from spend + totals; it must not read this split as truth.

Pure stdlib. Deterministic per --seed.

Examples:
  python3 tools/generate_realistic_data.py --seed 7 --weeks 104
  python3 tools/generate_realistic_data.py --seed 11 --messiness 3 --raw
  python3 tools/generate_realistic_data.py --seed 7 --load-workspace
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

LABEL = "SIMULATED-REALISTIC"
SOURCE = "realistic_simulator"
START = date(2024, 1, 1)  # a Monday

# state -> baseline weekly signups at trend/seasonality = 1.0
STATE_BASELINE: dict[str, float] = {
    "CA": 4200, "TX": 3600, "NY": 3300, "FL": 2900, "IL": 2100, "PA": 2000,
    "OH": 1850, "GA": 1750, "NC": 1650, "MI": 1550, "WA": 1450, "AZ": 1300,
}
STATE_NAMES = {
    "CA": "California", "TX": "Texas", "NY": "New York", "FL": "Florida",
    "IL": "Illinois", "PA": "Pennsylvania", "OH": "Ohio", "GA": "Georgia",
    "NC": "North Carolina", "MI": "Michigan", "WA": "Washington", "AZ": "Arizona",
}
# Abbreviations a client might plausibly send instead of the code/name.
STATE_VARIANTS = {
    "CA": ["California", "CA", "Calif."], "TX": ["Texas", "TX", "Tex."],
    "NY": ["New York", "NY", "N.Y."], "FL": ["Florida", "FL", "Fla."],
    "IL": ["Illinois", "IL", "Ill."], "PA": ["Pennsylvania", "PA", "Penn."],
    "OH": ["Ohio", "OH"], "GA": ["Georgia", "GA", "Ga."],
    "NC": ["North Carolina", "NC", "N. Carolina"], "MI": ["Michigan", "MI", "Mich."],
    "WA": ["Washington", "WA", "Wash."], "AZ": ["Arizona", "AZ", "Ariz."],
}

# channel -> generative parameters. claimed_inflation: how much the platform
# over-claims vs its true incremental effect (the credit problem, in numbers).
CHANNEL_PARAMS: dict[str, dict[str, float]] = {
    "meta":          {"base_spend": 26000, "strength": 0.50, "adstock": 0.35,
                      "half_sat_usd": 30000, "claimed_inflation": 2.2},
    "google_search": {"base_spend": 21000, "strength": 0.45, "adstock": 0.10,
                      "half_sat_usd": 22000, "claimed_inflation": 1.8},
    "tiktok":        {"base_spend": 14000, "strength": 0.12, "adstock": 0.25,
                      "half_sat_usd": 18000, "claimed_inflation": 3.0},
    "podcast":       {"base_spend": 7000,  "strength": 0.38, "adstock": 0.70,
                      "half_sat_usd": 9000,  "claimed_inflation": 1.5},
    "affiliate":     {"base_spend": 5000,  "strength": 0.25, "adstock": 0.15,
                      "half_sat_usd": 7000,  "claimed_inflation": 2.5},
}
CHANNEL_VARIANTS = {
    "meta": ["Meta", "meta_ads", "Facebook", "FB Ads"],
    "google_search": ["Google", "google_ads", "Google Search", "AdWords"],
    "tiktok": ["TikTok", "tiktok_ads", "TT"],
    "podcast": ["Podcast", "podcast_ads", "Pods"],
    "affiliate": ["Affiliate", "affiliates", "Partner"],
}

COLD_START_CHANNEL = "affiliate"
COLD_START_WEEK = 60          # affiliate appears here (no history before)
PAUSE_CHANNEL = "podcast"
PAUSE_WEEKS = (78, 82)        # podcast spend = 0 for weeks 78..81
VIRAL_WEEK = 88
VIRAL_STATES = ("CA", "TX", "NY")
VIRAL_MULTIPLIER = 1.6
COMPETITOR_WEEKS = (40, 48)   # competitor launch dip, weeks 40..47
COMPETITOR_STATES = ("FL", "GA", "NC")
COMPETITOR_MULTIPLIER = 0.82
TREND_PER_WEEK = 0.0025       # ~14%/yr baseline growth

# Messiness rates by level: 0 none, 1 light, 2 realistic (default), 3 heavy.
MESSINESS_RATES = {
    0: {"missing": 0.0,   "duplicate": 0.0,   "null_spend": 0.0,
        "null_sales": 0.0, "negative": 0.0,  "name_variant": 0.0,
        "date_variant": 0.0},
    1: {"missing": 0.01,  "duplicate": 0.005, "null_spend": 0.005,
        "null_sales": 0.005, "negative": 0.001, "name_variant": 0.25,
        "date_variant": 0.25},
    2: {"missing": 0.03,  "duplicate": 0.015, "null_spend": 0.015,
        "null_sales": 0.015, "negative": 0.003, "name_variant": 0.55,
        "date_variant": 0.55},
    3: {"missing": 0.07,  "duplicate": 0.04,  "null_spend": 0.04,
        "null_sales": 0.04, "negative": 0.008, "name_variant": 0.85,
        "date_variant": 0.85},
}
MESS_FEATURES = tuple(MESSINESS_RATES[2].keys())


def seasonality(week_index: int) -> float:
    """Annual cycle + explicit holiday spike (late Nov) + February trough."""
    woy = week_index % 52
    base = 1.0 + 0.15 * math.sin(2 * math.pi * (week_index - 40) / 52.0)
    if 46 <= woy <= 50:  # holiday ramp, peak week 48
        base += 0.35 * (1.0 - abs(woy - 48) / 3.0)
    if woy in (5, 6, 7):
        base -= 0.08
    return base


def holiday_spend_factor(week_index: int) -> float:
    """Shared ramp driving BOTH meta and google spend (collinearity trap)."""
    woy = week_index % 52
    if 44 <= woy <= 51:
        return 1.0 + 0.9 * (1.0 - abs(woy - 48) / 4.5)
    if woy in (0, 1, 2):
        return 0.75  # January budget hangover
    return 1.0


def _lognormal(rng: random.Random, sigma: float) -> float:
    return math.exp(rng.gauss(-0.5 * sigma * sigma, sigma))


def generate(
    seed: int = 7,
    weeks: int = 104,
    messiness: int = 2,
    disabled_features: frozenset[str] = frozenset(),
) -> dict:
    """Generate clean rows, raw rows, ground truth and messiness counts.

    Rows are plain dicts (stdlib only, no backend imports) so this script
    runs anywhere. Clean rows are contract-shaped; raw rows are the messy
    client-send version of the same underlying data.
    """
    if weeks < 20:
        raise ValueError("weeks must be >= 20 for the events to make sense")
    rng = random.Random(seed)
    rates = dict(MESSINESS_RATES[messiness])
    for f in disabled_features:
        rates[f] = 0.0
    states = sorted(STATE_BASELINE)
    channels = sorted(CHANNEL_PARAMS)

    # --- Spend paths -------------------------------------------------------
    # Meta + Google share the holiday factor AND a weekly budget shock:
    # their spend series move together on purpose (collinearity trap).
    shared_shock = [_lognormal(rng, 0.18) for _ in range(weeks)]
    spend: dict[tuple[str, str], list[float]] = {}
    for ch in channels:
        p = CHANNEL_PARAMS[ch]
        for st in states:
            scale = STATE_BASELINE[st] / 2500.0
            path = []
            for w in range(weeks):
                if ch == COLD_START_CHANNEL and w < COLD_START_WEEK:
                    path.append(0.0)
                    continue
                level = p["base_spend"] * scale
                if ch in ("meta", "google_search"):
                    level *= holiday_spend_factor(w) * shared_shock[w]
                    level *= _lognormal(rng, 0.07)  # small own-noise only
                else:
                    level *= 1.0 + 0.2 * math.sin(2 * math.pi * w / 26.0 + len(ch))
                    level *= _lognormal(rng, 0.22)
                if ch == "tiktok" and w >= 70:
                    level *= 1.8  # late budget ramp on the weak channel
                if ch == PAUSE_CHANNEL and PAUSE_WEEKS[0] <= w < PAUSE_WEEKS[1]:
                    level = 0.0
                path.append(round(max(level, 0.0), 2))
            spend[(ch, st)] = path

    # --- True contributions (adstock + saturation) -------------------------
    contribution: dict[tuple[str, str], list[float]] = {}
    for ch in channels:
        p = CHANNEL_PARAMS[ch]
        for st in states:
            carry = 0.0
            vals = []
            for w in range(weeks):
                carry = spend[(ch, st)][w] + p["adstock"] * carry
                saturated = carry / (carry + p["half_sat_usd"]) if carry > 0 else 0.0
                vals.append(p["strength"] * STATE_BASELINE[st] * saturated)
            contribution[(ch, st)] = vals

    # --- Observed totals with realistic noise/shocks -----------------------
    clean_rows: list[dict] = []
    true_totals: dict[str, float] = defaultdict(float)
    claimed_totals: dict[str, float] = defaultdict(float)
    baseline_total = 0.0
    observed_total = 0.0
    # Per (week, state, channel) true contribution, kept for claimed calc.
    true_cell: dict[tuple[int, str, str], float] = {}

    for w in range(weeks):
        week = START + timedelta(weeks=w)
        season = seasonality(w)
        trend = (1.0 + TREND_PER_WEEK) ** w
        weekly_shock = _lognormal(rng, 0.10) if rng.random() < 0.06 else 1.0
        for st in states:
            baseline = STATE_BASELINE[st] * trend * season
            baseline_total += baseline
            channel_true = {ch: contribution[(ch, st)][w] for ch in channels}
            for ch in channels:
                true_totals[ch] += channel_true[ch]
                true_cell[(w, st, ch)] = channel_true[ch]
            total = baseline + sum(channel_true.values())
            total *= _lognormal(rng, 0.06) * weekly_shock
            if w == VIRAL_WEEK and st in VIRAL_STATES:
                total *= VIRAL_MULTIPLIER
            if COMPETITOR_WEEKS[0] <= w < COMPETITOR_WEEKS[1] and st in COMPETITOR_STATES:
                total *= COMPETITOR_MULTIPLIER
            observed_total += total
            denom = sum(channel_true.values()) or 1.0
            for ch in channels:
                if ch == COLD_START_CHANNEL and w < COLD_START_WEEK:
                    continue  # channel does not exist yet: no row at all
                share = total * channel_true[ch] / denom if denom else 0.0
                share *= _lognormal(rng, 0.05)  # allocation is not exact truth
                claimed = (
                    channel_true[ch]
                    * CHANNEL_PARAMS[ch]["claimed_inflation"]
                    * _lognormal(rng, 0.15)
                )
                claimed_totals[ch] += claimed
                clean_rows.append(
                    {
                        "week_start": week.isoformat(),
                        "channel": ch,
                        "state": st,
                        "spend_usd": spend[(ch, st)][w],
                        "sales": round(share, 2),
                        "outcome_metric": "signups",
                        "source": SOURCE,
                        "is_sample": True,
                        "data_label": LABEL,
                        "_week_index": w,
                        "_claimed": round(claimed, 2),
                    }
                )

    # --- Corrupt: missing / nulls / negatives (apply to BOTH outputs) -----
    # Missing weeks and null cells are properties of the delivered data,
    # so the clean contract output keeps them (validation must catch them).
    counts: Counter = Counter()
    kept: list[dict] = []
    for row in clean_rows:
        if rng.random() < rates["missing"]:
            counts["missing_rows_dropped"] += 1
            continue
        r = dict(row)
        if rng.random() < rates["null_spend"]:
            r["spend_usd"] = None
            counts["null_spend_cells"] += 1
        if rng.random() < rates["null_sales"]:
            r["sales"] = None
            counts["null_sales_cells"] += 1
        if r["sales"] is not None and rng.random() < rates["negative"]:
            r["sales"] = -round(abs(r["sales"]) * rng.uniform(0.05, 0.4), 2)
            counts["negative_refund_rows"] += 1
        kept.append(r)
    clean_rows = kept

    # --- Raw output: name/date variants + duplicates + claimed column -----
    raw_rows: list[dict] = []
    date_formats = ["%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%Y/%m/%d"]
    for row in clean_rows:
        r = dict(row)
        if rng.random() < rates["name_variant"]:
            r["channel"] = rng.choice(CHANNEL_VARIANTS[row["channel"]])
            counts["channel_name_variants"] += 1
        if rng.random() < rates["name_variant"]:
            r["state"] = rng.choice(STATE_VARIANTS[row["state"]])
            counts["state_name_variants"] += 1
        week_date = date.fromisoformat(row["week_start"])
        if rng.random() < rates["date_variant"]:
            fmt = rng.choice(date_formats[1:])
            if rng.random() < 0.33:
                # Client reports week-ENDING Sunday instead of Monday start.
                week_date = week_date + timedelta(days=6)
                counts["week_ending_sunday_dates"] += 1
            r["week"] = week_date.strftime(fmt)
            counts["date_format_variants"] += 1
        else:
            r["week"] = row["week_start"]
        raw_rows.append(r)
        if rng.random() < rates["duplicate"]:
            raw_rows.append(dict(r))
            counts["duplicate_rows"] += 1
    rng.shuffle(raw_rows)  # clients never sort the file for you

    # Strip internal helpers from clean rows; raw keeps claimed separately.
    for r in clean_rows:
        r.pop("_week_index", None)
        r.pop("_claimed", None)
    for r in raw_rows:
        r.pop("_week_index", None)

    ground_truth = {
        "label": f"{LABEL} ground truth — known generative recipe, NOT observed data",
        "seed": seed,
        "weeks": weeks,
        "start": START.isoformat(),
        "messiness_level": messiness,
        "states": states,
        "channel_params": CHANNEL_PARAMS,
        "true_total_incremental_signups": {
            k: round(v, 1) for k, v in sorted(true_totals.items())
        },
        "platform_claimed_total_signups_claimed_not_truth": {
            k: round(v, 1) for k, v in sorted(claimed_totals.items())
        },
        "claimed_inflation_vs_true": {
            ch: round(claimed_totals[ch] / true_totals[ch], 2)
            if true_totals[ch] else None
            for ch in channels
        },
        "true_baseline_total_signups": round(baseline_total, 1),
        "observed_total_signups_before_messiness": round(observed_total, 1),
        "events": {
            "cold_start": {"channel": COLD_START_CHANNEL, "from_week": COLD_START_WEEK},
            "pause": {"channel": PAUSE_CHANNEL, "weeks": list(PAUSE_WEEKS)},
            "viral_outlier": {"week": VIRAL_WEEK, "states": list(VIRAL_STATES),
                              "multiplier": VIRAL_MULTIPLIER},
            "competitor_dip": {"weeks": list(COMPETITOR_WEEKS),
                               "states": list(COMPETITOR_STATES),
                               "multiplier": COMPETITOR_MULTIPLIER},
            "collinear_pair": ["meta", "google_search"],
            "weak_channel": "tiktok",
            "strong_delayed_channel": "podcast",
        },
        "messiness_injected_counts": dict(counts),
        "notes": (
            "TikTok is weak (strength 0.12) but claims 3x its true effect and "
            "ramps spend from week 70. Podcast is strong with 0.70 adstock and "
            "a 4-week pause at weeks 78-81. Affiliate cold-starts at week 60. "
            "Meta/Google spend share a holiday ramp + weekly shock "
            "(collinearity trap). Sales per contract row is a noisy "
            "proportional allocation of the observed total, not truth."
        ),
    }
    return {
        "clean_rows": clean_rows,
        "raw_rows": raw_rows,
        "ground_truth": ground_truth,
        "messiness_counts": dict(counts),
    }


CLEAN_FIELDS = ["week_start", "channel", "state", "spend_usd", "sales",
                "outcome_metric", "source", "is_sample", "data_label"]
RAW_FIELDS = ["week", "channel", "state", "spend_usd", "sales",
              "platform_claimed_conversions_claimed_not_truth", "data_label"]


def write_outputs(result: dict, out_dir: str, seed: int,
                  write_raw: bool = True, write_clean: bool = True) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    paths = {}
    if write_clean:
        p = os.path.join(out_dir, f"{LABEL}_seed{seed}_clean.csv")
        with open(p, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CLEAN_FIELDS, extrasaction="ignore")
            w.writeheader()
            for r in result["clean_rows"]:
                w.writerow({**r, "spend_usd": "" if r["spend_usd"] is None else r["spend_usd"],
                            "sales": "" if r["sales"] is None else r["sales"]})
        paths["clean_csv"] = p
    if write_raw:
        p = os.path.join(out_dir, f"{LABEL}_seed{seed}_raw.csv")
        with open(p, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=RAW_FIELDS, extrasaction="ignore")
            w.writeheader()
            for r in result["raw_rows"]:
                w.writerow({
                    "week": r["week"], "channel": r["channel"], "state": r["state"],
                    "spend_usd": "" if r["spend_usd"] is None else r["spend_usd"],
                    "sales": "" if r["sales"] is None else r["sales"],
                    "platform_claimed_conversions_claimed_not_truth": r["_claimed"],
                    "data_label": LABEL,
                })
        paths["raw_csv"] = p
    p = os.path.join(out_dir, f"{LABEL}_seed{seed}_ground_truth.json")
    with open(p, "w") as f:
        json.dump(result["ground_truth"], f, indent=2)
    paths["ground_truth_json"] = p
    return paths


def validation_summary(clean_rows: list[dict], raw_rows: list[dict]) -> dict | None:
    """Run rows through the backend contract validation, if importable.

    Raw rows are parsed the naive way (variant names/dates left as-is) to
    show exactly what validation catches before any cleaning/mapping.
    Returns None when the backend package is not importable (script still
    works standalone; run it from the repo with the backend venv for this).
    """
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    backend = os.path.join(repo_root, "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    try:
        from app.contract import ContractRow, validate_rows
    except Exception:
        return None

    def summarise(rows: list[ContractRow]) -> dict:
        report = validate_rows(rows)
        return {
            "row_count": report.row_count,
            "is_valid": report.is_valid,
            "error_counts_by_code": dict(Counter(e.code for e in report.errors)),
            "warning_counts_by_code": dict(Counter(w.code for w in report.warnings)),
        }

    clean = [
        ContractRow(week_start=date.fromisoformat(r["week_start"]),
                    channel=r["channel"], state=r["state"],
                    spend_usd=r["spend_usd"], sales=r["sales"],
                    outcome_metric=r["outcome_metric"], source=r["source"],
                    is_sample=True)
        for r in clean_rows
    ]
    raw_parsed, unparseable_dates = [], 0
    for r in raw_rows:
        parsed = None
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%Y/%m/%d"):
            try:
                from datetime import datetime
                parsed = datetime.strptime(r["week"], fmt).date()
                break
            except ValueError:
                continue
        if parsed is None:
            unparseable_dates += 1
            continue
        raw_parsed.append(
            ContractRow(week_start=parsed, channel=r["channel"], state=r["state"],
                        spend_usd=r["spend_usd"], sales=r["sales"],
                        outcome_metric="signups", source=SOURCE, is_sample=True)
        )
    return {
        "clean": summarise(clean),
        "raw_naive_parse": {**summarise(raw_parsed),
                            "unparseable_date_rows": unparseable_dates},
    }


def load_workspace(clean_rows: list[dict], db_path: str | None = None) -> dict:
    """Load clean rows as a SIMULATED workspace in the app DB.

    is_sample=True and kind='simulated': labelling is unmistakable and the
    sample/real separation invariant in db.replace_workspace_rows still
    holds (this workspace can never hold real rows).
    """
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    backend = os.path.join(repo_root, "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from app.contract import ContractRow, data_quality_report
    from app.db import (connect, get_or_create_simulated_workspace,
                        record_pull, replace_workspace_rows)

    if db_path is None:
        db_path = os.path.join(backend, "data", "agent.db")
    rows = [
        ContractRow(week_start=date.fromisoformat(r["week_start"]),
                    channel=r["channel"], state=r["state"],
                    spend_usd=r["spend_usd"], sales=r["sales"],
                    outcome_metric=r["outcome_metric"], source=SOURCE,
                    is_sample=True)
        for r in clean_rows
    ]
    conn = connect(db_path)
    workspace_id = get_or_create_simulated_workspace(
        conn,
        "Realistic Sim Co (SIMULATED)",
        f"{LABEL} data — generated by tools/generate_realistic_data.py "
        f"({SOURCE}); messy simulated test data, NOT a real company",
    )
    stored = replace_workspace_rows(conn, workspace_id, rows)
    quality = data_quality_report(rows)
    from datetime import datetime, timezone
    record_pull(conn, workspace_id, SOURCE,
                datetime.now(timezone.utc).isoformat(),
                {"rows_stored": stored}, quality)
    conn.close()
    return {"workspace_id": workspace_id, "rows_stored": stored,
            "db_path": db_path}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=f"Generate {LABEL} messy marketing test data (simulated, not real).")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--weeks", type=int, default=104)
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "output"))
    ap.add_argument("--messiness", type=int, choices=[0, 1, 2, 3], default=2,
                    help="0 none, 1 light, 2 realistic (default), 3 heavy")
    ap.add_argument("--raw", action="store_true",
                    help="write raw messy CSV (default: raw + clean both)")
    ap.add_argument("--clean", action="store_true",
                    help="write clean contract CSV (default: raw + clean both)")
    ap.add_argument("--load-workspace", action="store_true",
                    help="also load clean rows into the app DB as a SIMULATED workspace")
    ap.add_argument("--db", default=None, help="SQLite DB path for --load-workspace")
    for feature in MESS_FEATURES:
        ap.add_argument(f"--no-{feature.replace('_', '-')}", action="store_true",
                        help=f"disable messiness feature: {feature}")
    args = ap.parse_args(argv)

    disabled = frozenset(
        f for f in MESS_FEATURES if getattr(args, f"no_{f}"))
    result = generate(seed=args.seed, weeks=args.weeks,
                      messiness=args.messiness, disabled_features=disabled)
    write_raw = args.raw or not args.clean
    write_clean = args.clean or not args.raw
    paths = write_outputs(result, args.out, args.seed,
                          write_raw=write_raw, write_clean=write_clean)

    print(f"{LABEL} data generated (simulated test data — NOT real).")
    print(f"  seed={args.seed} weeks={args.weeks} messiness={args.messiness}"
          + (f" disabled={sorted(disabled)}" if disabled else ""))
    print(f"  clean rows: {len(result['clean_rows'])}  raw rows: {len(result['raw_rows'])}")
    print(f"  messiness injected: {result['messiness_counts']}")
    for kind, p in paths.items():
        print(f"  {kind}: {p}")
    summary = validation_summary(result["clean_rows"], result["raw_rows"])
    if summary:
        print("  contract validation — clean:", json.dumps(summary["clean"]))
        print("  contract validation — raw (naive parse):",
              json.dumps(summary["raw_naive_parse"]))
    else:
        print("  contract validation: backend not importable here; "
              "run with backend venv to see validation catch counts.")
    if args.load_workspace:
        loaded = load_workspace(result["clean_rows"], db_path=args.db)
        print(f"  loaded SIMULATED workspace: {loaded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
