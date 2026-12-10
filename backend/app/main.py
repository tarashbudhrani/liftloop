"""FastAPI app — Day 1: workspaces, contract table, connector status.

Nothing here hardcodes demo numbers: every figure served is computed from
rows in the database, which came from a connector or the labelled sample
loader.
"""

from __future__ import annotations

from collections import defaultdict
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .connectors.ga4_bigquery import SOURCE_NAME as GA4_SOURCE
from .contract import data_quality_report
from .db import connect, fetch_rows, list_workspaces, seed_trial_workspace

_conn = None


def get_conn():
    global _conn
    if _conn is None:
        _conn = connect(settings.database_path)
        seed_trial_workspace(_conn)
    return _conn


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_conn()
    yield


app = FastAPI(
    title="Always-On Incrementality Agent API",
    version="0.1.0",
    description=(
        "Human-in-the-loop experiment agent layer over Bayesian MMM + "
        "incrementality testing. Sample data is labelled SAMPLE everywhere; "
        "real connectors never mix with trial data."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "incrementality-agent", "day": 1}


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
    """Per-channel totals computed from stored rows (nothing hardcoded)."""
    workspace = _workspace_or_404(workspace_id)
    rows = fetch_rows(get_conn(), workspace_id, limit=100000)
    by_channel: dict[str, dict] = defaultdict(
        lambda: {"channel": "", "spend_usd": 0.0, "sales": 0.0, "weeks": set(), "states": set()}
    )
    for r in rows:
        c = by_channel[r.channel]
        c["channel"] = r.channel
        c["spend_usd"] += r.spend_usd or 0.0
        c["sales"] += r.sales
        c["weeks"].add(r.week_start)
        c["states"].add(r.state)
    channels = [
        {
            "channel": c["channel"],
            "total_spend_usd": round(c["spend_usd"], 2),
            "total_sales": round(c["sales"], 2),
            "week_count": len(c["weeks"]),
            "state_count": len(c["states"]),
        }
        for c in sorted(by_channel.values(), key=lambda x: -x["spend_usd"])
    ]
    return {
        "workspace": workspace,
        "channels": channels,
        "quality": data_quality_report(rows),
    }


@app.get("/api/connectors/ga4/status")
def ga4_status() -> dict:
    """Honest connector status: configured only when a GCP project is set."""
    configured = settings.gcp_project is not None
    return {
        "connector": GA4_SOURCE,
        "dataset": settings.ga4_dataset,
        "configured": configured,
        "live_pull_available": configured,
        "detail": (
            "GCP project configured; live BigQuery pull available."
            if configured
            else "Pending a free-tier Google Cloud project + BigQuery API "
            "enablement + authentication. Connector code is implemented and "
            "tested against recorded-schema responses; no live data has been "
            "pulled yet."
        ),
        "known_limits": (
            "Real Google Merchandise Store event data, obfuscated, "
            "~Nov 2020–Jan 2021, revenue by source/medium x state, no ad spend."
        ),
    }
