"""CLI: fit the MMM for a workspace and store the run.

Usage (from backend/):
    .venv/bin/python -m app.fit_mmm --workspace 1
    .venv/bin/python -m app.fit_mmm --workspace 3 --draws 500 --tune 500
    .venv/bin/python -m app.fit_mmm --company favorita   # Phase 2 retail

Fitting is deliberately a CLI/job action, never an API request: MCMC
takes minutes on CPU and the public demo (Render free tier) must not
attempt it on request. The API serves the latest stored run.

Exit codes: 0 fitted+stored, 2 workspace not fittable (reason printed),
1 other error.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from .config import settings
from .db import company_workspace, connect, fetch_rows, list_workspaces, record_model_run
from .mmm.engine import FitConfig, NotFittableError
from .mmm.prepare import prepare_national_weekly
from .seed import seed_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=int, default=None)
    parser.add_argument("--company", default=None,
                        help="Company slug (favorita|walmart|rossmann); "
                             "resolves to its bound workspace")
    parser.add_argument("--draws", type=int, default=1000)
    parser.add_argument("--tune", type=int, default=1000)
    parser.add_argument("--chains", type=int, default=4)
    parser.add_argument("--target-accept", type=float, default=0.90)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--db", default=None, help="SQLite path (default: settings)")
    args = parser.parse_args(argv)

    if (args.workspace is None) == (args.company is None):
        print("Pass exactly one of --workspace or --company.", file=sys.stderr)
        return 1
    conn = connect(args.db or settings.database_path)
    seed_all(conn)
    if args.company is not None:
        workspace = company_workspace(conn, args.company)
        if workspace is None:
            print(
                f"No workspace loaded for company {args.company!r} yet. "
                f"Run: python -m app.load_retail --company {args.company}",
                file=sys.stderr,
            )
            return 1
        args.workspace = workspace["id"]
    else:
        workspace = next(
            (w for w in list_workspaces(conn) if w["id"] == args.workspace),
            None,
        )
    if workspace is None:
        print(f"Workspace {args.workspace} not found.", file=sys.stderr)
        return 1
    print(f"Fitting workspace {workspace['id']}: {workspace['name']}")

    rows = fetch_rows(conn, args.workspace, limit=100000)
    try:
        prepared = prepare_national_weekly(rows)
    except NotFittableError as e:
        print(f"NOT FITTABLE: {e}", file=sys.stderr)
        return 2
    print("Preparation:", json.dumps(prepared.report, indent=1))

    from .mmm.pymc_engine import PyMCMarketingEngine

    config = FitConfig(
        draws=args.draws,
        tune=args.tune,
        chains=args.chains,
        target_accept=args.target_accept,
        random_seed=args.seed,
    )
    result = PyMCMarketingEngine().fit(prepared, config)
    payload = result.to_dict()
    run_id = record_model_run(
        conn,
        args.workspace,
        datetime.now(timezone.utc).isoformat(),
        payload,
    )
    print(f"\nStored model run #{run_id} in {result.runtime_seconds:.1f}s")
    print(
        f"Diagnostics: {result.diagnostics.verdict} "
        f"(max R-hat {result.diagnostics.max_r_hat}, "
        f"min ESS {result.diagnostics.min_ess_bulk}, "
        f"divergences {result.diagnostics.divergences})"
    )
    print(
        f"Baseline: {result.baseline_median:,.0f} "
        f"[{result.baseline_range_low:,.0f} .. {result.baseline_range_high:,.0f}] "
        f"of {result.total_outcome:,.0f} total {result.outcome_metric}"
    )
    for c in result.channels:
        lever = workspace.get("lever_label") or "spend"
        print(
            f"  {c.channel:15s} {lever} {c.total_spend_usd:>12,.0f}  "
            f"incremental {c.estimate_median:>10,.0f}  "
            f"90% range [{c.range_low:,.0f} .. {c.range_high:,.0f}]  "
            f"rel.width {c.relative_range_width:.2f}  "
            f"cost/outcome ${c.cost_per_outcome_median}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
