"""Load a Kaggle retail dataset into its company workspace (Phase 2).

Pipeline: (download with operator credentials | local --data-dir) ->
aggregate to week-level contract rows -> validate against the retail
registries -> replace the company workspace rows -> record the pull
with stats + quality. Only derived aggregates are stored; raw Kaggle
files stay in the server cache and are never redistributed.

Validation stance: structural problems (empty aggregation, missing
files, no lever anywhere) refuse the load and store nothing. Real-data
warts that validation flags — e.g. a week x family x province cell
whose unit sales sum negative because returns exceeded sales — are
stored, counted in the quality report, and shown in the UI data
quality panel. They are never floored or silently dropped; the MMM
preparation layer excludes and counts them at fit time.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .connectors import kaggle_retail
from .connectors.errors import ConnectorDataError
from .contract import data_quality_report, validate_rows
from .db import (
    get_or_create_company_workspace,
    record_pull,
    replace_workspace_rows,
)


def load_retail_workspace(
    conn: sqlite3.Connection,
    settings,
    slug: str,
    data_dir: Optional[str | Path] = None,
    dry_run: bool = False,
    transport=None,
) -> dict:
    """Aggregate + (unless dry_run) store one company's retail data.

    ``data_dir`` points at already-extracted competition files (local
    operator download or test fixtures); without it the connector
    downloads via the Kaggle API using env credentials. Idempotent:
    a reload replaces the workspace rows wholesale.
    """
    spec = kaggle_retail.get_spec(slug)
    if data_dir is not None:
        directory = Path(data_dir)
        origin = "local_data_dir"
    else:
        directory = kaggle_retail.download_competition(
            settings, slug, transport=transport
        )
        origin = "kaggle_api_download"

    result = kaggle_retail.aggregate(slug, directory)
    rows = result.rows
    if all((r.spend_usd or 0) <= 0 for r in rows):
        raise ConnectorDataError(
            f"{spec.company_name} aggregation has no promotion/price "
            "lever anywhere — refusing to store a workspace the MMM "
            "could never fit. Check the source files."
        )
    validation = validate_rows(
        rows,
        known_channels=spec.known_channels,
        known_states=spec.known_states,
        known_state_prefixes=spec.known_state_prefixes,
    )
    quality = data_quality_report(
        rows,
        known_channels=spec.known_channels,
        known_states=spec.known_states,
        known_state_prefixes=spec.known_state_prefixes,
    )
    stats = {
        **result.stats,
        "origin": origin,
        "validation_errors": len(validation.errors),
        "validation_warnings": len(validation.warnings),
        "dry_run": dry_run,
    }
    if dry_run:
        return {
            "company_slug": slug,
            "company_name": spec.company_name,
            "workspace_id": None,
            "rows_stored": 0,
            "stats": stats,
            "quality": quality,
        }

    workspace_id = get_or_create_company_workspace(
        conn,
        company_slug=slug,
        name=spec.workspace_name,
        source_label=spec.source_label,
        lever_label=spec.lever_label,
        lever_unit=spec.lever_unit,
        outcome_label=spec.outcome_label,
    )
    stored = replace_workspace_rows(conn, workspace_id, rows)
    pulled_at = datetime.now(timezone.utc).isoformat()
    record_pull(conn, workspace_id, spec.source, pulled_at, stats, quality)
    return {
        "company_slug": slug,
        "company_name": spec.company_name,
        "workspace_id": workspace_id,
        "workspace_name": spec.workspace_name,
        "pulled_at": pulled_at,
        "rows_stored": stored,
        "stats": stats,
        "quality": quality,
    }
