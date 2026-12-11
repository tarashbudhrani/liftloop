"""FastAPI app — workspaces, contract table, connector status + pulls.

Nothing here hardcodes demo numbers: every figure served is computed from
rows in the database, which came from a connector or the labelled sample
loader. Connector statuses are honest: "connected_live" only when real
rows are actually stored; pending states name the human next step.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .connectors.errors import ConnectorDataError, ConnectorNotConfigured
from .connectors.ga4_bigquery import SOURCE_NAME as GA4_SOURCE
from .connectors.ga4_bigquery import GoogleBigQueryRunner
from .connectors.registry import list_connector_statuses
from .contract import data_quality_report
from .db import connect, fetch_rows, latest_model_run, latest_pull, list_workspaces
from .ga4_workspace import load_ga4_workspace
from .mmm.engine import NotFittableError
from .mmm.prepare import prepare_national_weekly
from .seed import seed_all

_conn = None


def get_conn():
    global _conn
    if _conn is None:
        _conn = connect(settings.database_path)
        # Fresh deploy (empty/ephemeral DB): SAMPLE + SIMULATED workspaces
        # auto-seed so the demo works immediately. Idempotent on restart.
        # GA4 REAL workspace appears only after a real pull.
        seed_all(_conn)
    return _conn


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_conn()
    yield


app = FastAPI(
    title="Always-On Incrementality Agent API",
    version="0.2.0",
    description=(
        "Human-in-the-loop experiment agent layer over Bayesian MMM + "
        "incrementality testing. Sample data is labelled SAMPLE everywhere; "
        "real connectors never mix with trial data."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "incrementality-agent", "day": 3}


@app.get("/api/workspaces")
def workspaces() -> dict:
    return {"workspaces": list_workspaces(get_conn())}


def _workspace_or_404(workspace_id: int) -> dict:
    for w in list_workspaces(get_conn()):
        if w["id"] == workspace_id:
            return w
    raise HTTPException(status_code=404, detail=f"Workspace {workspace_id} not found")


@app.get("/api/workspaces/{workspace_id}/contract")
def contract_table(
    workspace_id: int,
    channel: Optional[str] = None,
    state: Optional[str] = None,
    limit: int = Query(default=500, ge=1, le=20000),
) -> dict:
    """The clean contract table for a workspace, plus its quality report."""
    workspace = _workspace_or_404(workspace_id)
    rows = fetch_rows(get_conn(), workspace_id, channel=channel, state=state, limit=limit)
    return {
        "workspace": workspace,
        "rows": [r.model_dump(mode="json") for r in rows],
        "quality": data_quality_report(rows),
    }


@app.get("/api/workspaces/{workspace_id}/summary")
def workspace_summary(workspace_id: int) -> dict:
    """Per-channel totals computed from stored rows (nothing hardcoded).

    Totals are null — never a fake zero — when the source carries no such
    measure (GA4 feed has no spend; Meta/Google feeds have no sales).
    """
    workspace = _workspace_or_404(workspace_id)
    rows = fetch_rows(get_conn(), workspace_id, limit=100000)
    by_channel: dict[str, dict] = defaultdict(
        lambda: {
            "channel": "",
            "spend_usd": 0.0,
            "spend_rows": 0,
            "sales": 0.0,
            "sales_rows": 0,
            "weeks": set(),
            "states": set(),
        }
    )
    for r in rows:
        c = by_channel[r.channel]
        c["channel"] = r.channel
        if r.spend_usd is not None:
            c["spend_usd"] += r.spend_usd
            c["spend_rows"] += 1
        if r.sales is not None:
            c["sales"] += r.sales
            c["sales_rows"] += 1
        c["weeks"].add(r.week_start)
        c["states"].add(r.state)
    channels = [
        {
            "channel": c["channel"],
            "total_spend_usd": round(c["spend_usd"], 2) if c["spend_rows"] else None,
            "total_sales": round(c["sales"], 2) if c["sales_rows"] else None,
            "week_count": len(c["weeks"]),
            "state_count": len(c["states"]),
        }
        for c in sorted(
            by_channel.values(),
            key=lambda x: -(x["spend_usd"] if x["spend_rows"] else x["sales"]),
        )
    ]
    return {
        "workspace": workspace,
        "channels": channels,
        "quality": data_quality_report(rows),
        "latest_pull": latest_pull(get_conn(), workspace_id),
    }


@app.get("/api/connectors")
def connectors() -> dict:
    """Connect-your-accounts list with honest per-connector status."""
    return {"connectors": list_connector_statuses(settings, get_conn())}


@app.get("/api/connectors/ga4/status")
def ga4_status() -> dict:
    """Honest GA4 status: connected_live only when real rows are stored."""
    entry = next(
        c for c in list_connector_statuses(settings, get_conn()) if c["id"] == "ga4_bigquery"
    )
    return {
        "connector": GA4_SOURCE,
        "dataset": settings.ga4_dataset,
        "status": entry["status"],
        "configured": entry["configured"],
        "live_pull_available": entry["configured"],
        "detail": entry["detail"],
        "next_step": entry["next_step"],
        "known_limits": entry["known_limits"],
        "workspace": entry["workspace"],
    }


@app.post("/api/connectors/ga4/pull")
def ga4_pull() -> dict:
    """Run the live GA4 BigQuery pull into its connected workspace.

    503 with setup instructions when no GCP project is configured — never
    a fake success. Credentials come from the environment only.
    """
    try:
        runner = GoogleBigQueryRunner(settings.gcp_project)
    except ConnectorNotConfigured as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    try:
        result = load_ga4_workspace(get_conn(), runner, settings.ga4_dataset)
    except (ConnectorDataError, ValueError) as e:
        raise HTTPException(status_code=502, detail=f"GA4 pull failed: {e}") from e
    return result


@app.get("/api/workspaces/{workspace_id}/channel-truth")
def channel_truth(workspace_id: int) -> dict:
    """Latest stored MMM fit for a workspace (Channel Truth screen).

    Fitting is a CLI/job action (`python -m app.fit_mmm --workspace <id>`);
    this endpoint never triggers MCMC. States are honest: "fitted" with
    the stored run, "not_fitted" when fittable but no run exists yet, or
    "not_fittable" with the reason (e.g. revenue-only workspace).
    """
    workspace = _workspace_or_404(workspace_id)
    run = latest_model_run(get_conn(), workspace_id)
    if run is not None:
        return {"workspace": workspace, "status": "fitted", "run": run}
    rows = fetch_rows(get_conn(), workspace_id, limit=100000)
    try:
        prepared = prepare_national_weekly(rows)
    except NotFittableError as e:
        return {
            "workspace": workspace,
            "status": "not_fittable",
            "reason": str(e),
            "run": None,
        }
    return {
        "workspace": workspace,
        "status": "not_fitted",
        "reason": (
            "This workspace is fittable but no MMM run is stored yet. "
            f"Run: python -m app.fit_mmm --workspace {workspace_id} "
            f"({prepared.report['weeks_in_fit']} weeks, channels: "
            f"{', '.join(prepared.channels)})."
        ),
        "run": None,
    }
