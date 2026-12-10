"""Connector registry — honest status for the "Connect your accounts" flow.

No fake "connected" states: a connector is only "connected_live" when real
rows from it are actually stored in a connected workspace. Configured-but-
never-pulled, pending-credentials, and trial are distinct, named states,
each with the concrete next step a human must take.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from ..config import Settings
from . import ga4_bigquery, google_ads, meta_ads


def _connected_workspace(conn: Optional[sqlite3.Connection], source: str) -> Optional[dict]:
    """Connected workspace holding rows from `source`, if one exists."""
    if conn is None:
        return None
    row = conn.execute(
        """
        SELECT w.id, w.name, COUNT(r.id) AS row_count
        FROM workspaces w
        JOIN contract_rows r ON r.workspace_id = w.id AND r.source = ?
        WHERE w.kind = 'connected'
        GROUP BY w.id
        ORDER BY w.id
        LIMIT 1
        """,
        (source,),
    ).fetchone()
    if row is None:
        return None
    return {"workspace_id": row["id"], "workspace_name": row["name"], "row_count": row["row_count"]}


def list_connector_statuses(
    settings: Settings, conn: Optional[sqlite3.Connection] = None
) -> list[dict]:
    statuses: list[dict] = []

    # --- Sample trial workspace -------------------------------------------
    statuses.append(
        {
            "id": "sample_trial",
            "name": "Sample Company (trial workspace)",
            "provides": "spend + signups (generated, known ground truth)",
            "status": "trial",
            "configured": True,
            "detail": (
                "Pre-loaded SAMPLE data so the full loop can be tried with "
                "no accounts connected. Labelled SAMPLE everywhere; never "
                "mixed with real data."
            ),
            "next_step": "Connect a real source below to switch to live numbers.",
            "known_limits": "Generated data, not a real company.",
            "workspace": None,
        }
    )

    # --- GA4 BigQuery ------------------------------------------------------
    ga4_ws = _connected_workspace(conn, ga4_bigquery.SOURCE_NAME)
    if ga4_ws is not None:
        ga4_status, ga4_detail = "connected_live", (
            f"Live pull stored: {ga4_ws['row_count']} contract rows in "
            f"workspace '{ga4_ws['workspace_name']}'."
        )
        ga4_next = "Re-run the pull anytime (POST /api/connectors/ga4/pull)."
    elif settings.gcp_project:
        ga4_status, ga4_detail = "configured_not_pulled", (
            "Google Cloud project configured; no pull stored yet."
        )
        ga4_next = "Run the first pull (POST /api/connectors/ga4/pull)."
    else:
        ga4_status, ga4_detail = "pending_credentials", (
            "Pending a free-tier Google Cloud project + BigQuery API "
            "enablement + authentication. Connector code is implemented "
            "and tested; no live data has been pulled yet."
        )
        ga4_next = (
            "Create a free-tier GCP project, enable the BigQuery API, set "
            "GOOGLE_CLOUD_PROJECT and GOOGLE_APPLICATION_CREDENTIALS."
        )
    statuses.append(
        {
            "id": "ga4_bigquery",
            "name": "GA4 BigQuery — Google Merchandise Store",
            "provides": "revenue by source/medium x region (no ad spend)",
            "status": ga4_status,
            "configured": settings.gcp_project is not None,
            "detail": ga4_detail,
            "next_step": ga4_next,
            "known_limits": (
                "Real Google Merchandise Store event data, obfuscated, "
                "~Nov 2020–Jan 2021, global regions (not US-only), no ad spend."
            ),
            "workspace": ga4_ws,
        }
    )

    # --- Meta Marketing API ------------------------------------------------
    meta_configured = bool(settings.meta_access_token and settings.meta_ad_account_id)
    statuses.append(
        {
            "id": "meta_ads",
            "name": "Meta Marketing API (Facebook/Instagram ads)",
            "provides": "spend by state (claimed conversions never ingested)",
            "status": "configured_not_pulled" if meta_configured else "pending_app_review",
            "configured": meta_configured,
            "detail": (
                "Credentials configured; no pull stored yet."
                if meta_configured
                else "Connector built and fixture-tested; no Meta credentials "
                "exist yet. No live data has been pulled and none is claimed."
            ),
            "next_step": (
                "Run the first pull against the ad account."
                if meta_configured
                else "Create a Meta developer app, get ads_read via App "
                "Review + business verification, create a test ad account, "
                "then set META_ACCESS_TOKEN and META_AD_ACCOUNT_ID."
            ),
            "known_limits": (
                "Production access is app-review gated; test ad accounts "
                "hold no real spend."
            ),
            "workspace": _connected_workspace(conn, meta_ads.SOURCE_NAME),
        }
    )

    # --- Google Ads API ----------------------------------------------------
    gads_configured = bool(
        settings.google_ads_developer_token and settings.google_ads_customer_id
    )
    statuses.append(
        {
            "id": "google_ads",
            "name": "Google Ads API",
            "provides": "spend (cost) by state (claimed conversions never ingested)",
            "status": (
                "configured_not_pulled" if gads_configured else "pending_developer_token"
            ),
            "configured": gads_configured,
            "detail": (
                "Developer token + customer id configured; no pull stored yet."
                if gads_configured
                else "Connector built and fixture-tested; no developer token "
                "exists yet. No live data has been pulled and none is claimed."
            ),
            "next_step": (
                "Complete OAuth (refresh token) and run the first pull."
                if gads_configured
                else "Apply for a Google Ads developer token (access-level "
                "approval can take days), create an OAuth client + test "
                "customer account, then set GOOGLE_ADS_DEVELOPER_TOKEN and "
                "GOOGLE_ADS_CUSTOMER_ID."
            ),
            "known_limits": (
                "Developer-token approval is gated; test accounts hold no "
                "serving data — real spend needs a real client account."
            ),
            "workspace": _connected_workspace(conn, google_ads.SOURCE_NAME),
        }
    )

    return statuses
