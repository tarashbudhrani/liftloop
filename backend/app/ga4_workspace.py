"""Load the live GA4 BigQuery pull into its own connected workspace.

The GA4 workspace is REAL data (is_sample=False), strictly separate from the
sample trial workspace. Each pull replaces the workspace rows wholesale and
records stats (including skipped null-revenue rows) + the data-quality
report, so the dashboard shows exactly what was pulled and what was skipped.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .connectors.ga4_bigquery import SOURCE_NAME, BigQueryRunner, fetch_contract_rows
from .contract import data_quality_report, validate_rows
from .db import (
    get_or_create_connected_workspace,
    record_pull,
    replace_workspace_rows,
)

GA4_WORKSPACE_NAME = "GA4 Merchandise Store (connected)"
GA4_SOURCE_LABEL = (
    "REAL data — live pull from bigquery-public-data."
    "ga4_obfuscated_sample_ecommerce (Google Merchandise Store, obfuscated, "
    "revenue by source/medium x region, no ad spend)"
)


def load_ga4_workspace(
    conn: sqlite3.Connection, runner: BigQueryRunner, dataset: str
) -> dict:
    """Pull, validate, store. Raises on connector/data errors; stores nothing
    if validation has errors (warnings are recorded, not hidden)."""
    stats: dict = {}
    rows = fetch_contract_rows(runner, dataset, stats=stats)
    report = validate_rows(rows)
    if not report.is_valid:
        raise ValueError(
            "GA4 pull failed contract validation: "
            + "; ".join(e.message for e in report.errors[:5])
        )
    quality = data_quality_report(rows)
    workspace_id = get_or_create_connected_workspace(
        conn, GA4_WORKSPACE_NAME, GA4_SOURCE_LABEL
    )
    stored = replace_workspace_rows(conn, workspace_id, rows)
    pulled_at = datetime.now(timezone.utc).isoformat()
    record_pull(conn, workspace_id, SOURCE_NAME, pulled_at, stats, quality)
    return {
        "workspace_id": workspace_id,
        "workspace_name": GA4_WORKSPACE_NAME,
        "connector": SOURCE_NAME,
        "pulled_at": pulled_at,
        "rows_stored": stored,
        "stats": stats,
        "quality": quality,
    }
