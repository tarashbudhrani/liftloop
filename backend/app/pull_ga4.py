"""CLI: run the live GA4 BigQuery pull into the connected workspace.

Usage (from backend/):
    GOOGLE_CLOUD_PROJECT=<project> \
    GOOGLE_APPLICATION_CREDENTIALS=<path to service-account key, outside repo> \
    python -m app.pull_ga4

The key file is referenced only by env var; it is never read into code,
printed, copied, or committed.
"""

from __future__ import annotations

import json
import sys

from .config import settings
from .connectors.errors import ConnectorDataError, ConnectorNotConfigured
from .connectors.ga4_bigquery import GoogleBigQueryRunner
from .db import connect, seed_trial_workspace
from .ga4_workspace import load_ga4_workspace


def main() -> int:
    try:
        runner = GoogleBigQueryRunner(settings.gcp_project)
    except ConnectorNotConfigured as e:
        print(f"Not configured: {e}", file=sys.stderr)
        return 2
    conn = connect(settings.database_path)
    seed_trial_workspace(conn)
    try:
        result = load_ga4_workspace(conn, runner, settings.ga4_dataset)
    except (ConnectorDataError, ValueError) as e:
        print(f"Pull failed: {e}", file=sys.stderr)
        return 1
    quality = result["quality"]
    print(
        json.dumps(
            {
                "workspace_id": result["workspace_id"],
                "workspace_name": result["workspace_name"],
                "pulled_at": result["pulled_at"],
                "rows_stored": result["rows_stored"],
                "stats": result["stats"],
                "week_range": quality.get("week_range"),
                "week_count": quality.get("week_count"),
                "channels": quality.get("channels"),
                "state_count": quality.get("state_count"),
                "validation_errors": len(quality["validation"]["errors"]),
                "validation_warnings": len(quality["validation"]["warnings"]),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
