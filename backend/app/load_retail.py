"""CLI: load a Kaggle retail dataset into its company workspace.

Usage (from backend/):
    KAGGLE_USERNAME=<user> KAGGLE_KEY=<api-key> \\
        .venv/bin/python -m app.load_retail --company favorita
    .venv/bin/python -m app.load_retail --company walmart \\
        --data-dir /path/to/extracted/m5-files
    .venv/bin/python -m app.load_retail --company rossmann --dry-run

Credentials come from the environment only; they are never printed,
stored, or committed. The operator must accept each competition's
rules on kaggle.com first — Kaggle returns 403 (reported here as
rules_not_accepted) until then. Raw competition files are cached
outside the repo and never redistributed; only derived week-level
aggregates are stored. Reloading is idempotent (rows are replaced).

Exit codes: 0 loaded (or dry-run OK), 2 not configured / rules not
accepted, 1 other error.
"""

from __future__ import annotations

import argparse
import json
import sys

from .config import settings
from .connectors.errors import ConnectorDataError, ConnectorNotConfigured
from .connectors.kaggle_retail import SPECS, RulesNotAccepted
from .db import connect
from .retail_workspace import load_retail_workspace
from .seed import seed_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company", required=True, choices=sorted(SPECS))
    parser.add_argument(
        "--data-dir", default=None,
        help="Directory of already-extracted competition files "
             "(skips the Kaggle API download).",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Download/aggregate/validate and report, store nothing.",
    )
    parser.add_argument("--db", default=None,
                        help="SQLite path (default: settings)")
    args = parser.parse_args(argv)

    conn = connect(args.db or settings.database_path)
    seed_all(conn)
    try:
        result = load_retail_workspace(
            conn, settings, args.company,
            data_dir=args.data_dir, dry_run=args.dry_run,
        )
    except ConnectorNotConfigured as e:
        print(f"Not configured: {e}", file=sys.stderr)
        return 2
    except RulesNotAccepted as e:
        print(f"rules_not_accepted: {e}", file=sys.stderr)
        return 2
    except (ConnectorDataError, ValueError) as e:
        print(f"Load failed: {e}", file=sys.stderr)
        return 1

    quality = result["quality"]
    print(json.dumps({
        "company": result["company_slug"],
        "workspace_id": result["workspace_id"],
        "dry_run": args.dry_run,
        "rows_stored": result["rows_stored"],
        "week_range": quality.get("week_range"),
        "week_count": quality.get("week_count"),
        "channels": quality.get("channels"),
        "state_count": quality.get("state_count"),
        "validation_errors": len(quality["validation"]["errors"]),
        "validation_warnings": len(quality["validation"]["warnings"]),
        "stats": result["stats"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
