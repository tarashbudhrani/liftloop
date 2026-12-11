"""Export a retail company's derived aggregates + fitted run as seed data.

The public deployment (Render free tier) has ephemeral SQLite, so real
company workspaces would vanish on every redeploy. Following the
pre-computed demo-run pattern, this exports ONLY the derived
week-level aggregates (never raw Kaggle rows — the competition
licence is non-commercial / no-redistribution) plus the exact fitted
Channel Truth run, gzipped, to
``backend/app/seed_data/<slug>_seed.json.gz``. ``app.seed`` loads it
idempotently on startup; company scoping still applies, so only that
company's members can see the workspace.

Usage (after load_retail + fit_mmm against a local DB):
    cd backend && .venv/bin/python ../tools/export_retail_seed.py \
        --company favorita --db /tmp/liftloop-retail.db
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from app.connectors.kaggle_retail import SPECS  # noqa: E402
from app.db import company_workspace, fetch_rows, latest_model_run, latest_pull  # noqa: E402

SEED_DIR = os.path.join(
    os.path.dirname(__file__), "..", "backend", "app", "seed_data",
)

SEEDED_NOTE = (
    " Derived aggregates seeded for the ephemeral public host; "
    "non-commercial Kaggle licence — raw data is not redistributed, "
    "only these derived aggregates are stored."
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True, choices=sorted(SPECS))
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    spec = SPECS[args.company]
    out = args.out or os.path.join(SEED_DIR, f"{args.company}_seed.json.gz")

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    workspace = company_workspace(conn, args.company)
    if workspace is None or workspace["row_count"] == 0:
        print(f"No {args.company} workspace rows in DB; load first.",
              file=sys.stderr)
        return 1
    rows = fetch_rows(conn, workspace["id"], limit=1_000_000)
    run = latest_model_run(conn, workspace["id"])
    pull = latest_pull(conn, workspace["id"])
    label = spec.source_label + SEEDED_NOTE

    weeks = sorted({r.week_start.isoformat() for r in rows})
    channels = sorted({r.channel for r in rows})
    states = sorted({r.state for r in rows})
    wi = {w: i for i, w in enumerate(weeks)}
    ci = {c: i for i, c in enumerate(channels)}
    si = {s: i for i, s in enumerate(states)}
    payload = {
        "label": label,
        "origin": "precomputed_seed",
        "source": spec.source,
        "company_slug": args.company,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "loaded_at": pull["pulled_at"] if pull else None,
        "stats": pull["stats"] if pull else {},
        "quality": pull["quality"] if pull else {},
        "workspace": {
            "name": spec.workspace_name,
            "source_label": label,
            "lever_label": spec.lever_label,
            "lever_unit": spec.lever_unit,
            "outcome_label": spec.outcome_label,
        },
        "weeks": weeks,
        "channels": channels,
        "states": states,
        "outcome_metric": rows[0].outcome_metric,
        # [week_idx, channel_idx, state_idx, lever, outcome]
        "rows": [
            [wi[r.week_start.isoformat()], ci[r.channel], si[r.state],
             r.spend_usd, r.sales]
            for r in rows
        ],
        "model_run": (
            {
                "fitted_at": run["fitted_at"],
                "origin": "precomputed_seed",
                "result": run["result"],
            }
            if run else None
        ),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    with gzip.open(out, "wb", compresslevel=9) as f:
        f.write(raw)
    print(
        f"Wrote {out}: {len(rows)} aggregate rows, {len(weeks)} weeks, "
        f"{len(channels)} channels, {len(states)} states; "
        f"json {len(raw)/1e6:.2f} MB -> gz "
        f"{os.path.getsize(out)/1e6:.2f} MB; "
        f"model_run={'yes' if run else 'none'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
