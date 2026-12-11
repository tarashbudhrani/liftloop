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

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import auth as auth_flow
from .config import settings
from .connectors import oauth as oauth_flow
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
    title="LiftLoop API",
    version="0.3.0",
    description=(
        "LiftLoop — incrementality, always on. Bayesian MMM + geo "
        "incrementality testing with human approval gates."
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


def _oauth_cfg_or_404(provider: str):
    cfg = oauth_flow.provider_oauth(settings, provider)
    if cfg is None:
        raise HTTPException(status_code=404, detail=f"Unknown OAuth provider {provider}")
    return cfg


@app.get("/api/connectors/{provider}/oauth/start")
def oauth_start(provider: str, request: Request):
    """Begin the OAuth connect flow for Meta / Google Ads.

    Configured: 302 to the provider's real authorize URL.
    Not configured: 503 setup_required naming the missing env vars —
    never a fake connection.
    """
    cfg = _oauth_cfg_or_404(provider)
    missing = oauth_flow.missing_setup(cfg)
    if missing:
        return JSONResponse(
            status_code=503,
            content={
                "status": "setup_required",
                "provider": provider,
                "missing_env": missing,
                "detail": (
                    f"{provider} app credentials are not configured on this "
                    f"deployment. Set {', '.join(missing)} to enable the "
                    "OAuth connect flow."
                ),
            },
        )
    redirect_uri = cfg.redirect_uri or oauth_flow.default_redirect_uri(
        str(request.base_url), provider
    )
    state = oauth_flow.issue_state(provider)
    return RedirectResponse(
        oauth_flow.build_authorize_url(cfg, redirect_uri, state), status_code=302
    )


@app.get("/api/connectors/{provider}/oauth/callback")
def oauth_callback(
    provider: str,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    """OAuth redirect target: validate state, exchange code, store grant.

    Redirects back to the frontend Connections screen with an honest
    result flag. A stored grant is "authorized" — connector status only
    becomes connected_live once real rows are pulled and stored.
    """
    cfg = _oauth_cfg_or_404(provider)
    back = f"{settings.frontend_url.rstrip('/')}/connections"
    if error:
        return RedirectResponse(f"{back}?connect={provider}&result=denied", 302)
    if not oauth_flow.consume_state(provider, state):
        return RedirectResponse(f"{back}?connect={provider}&result=bad_state", 302)
    if not code:
        return RedirectResponse(f"{back}?connect={provider}&result=no_code", 302)
    redirect_uri = cfg.redirect_uri or oauth_flow.default_redirect_uri(
        str(request.base_url), provider
    )
    try:
        token_response = oauth_flow.exchange_code(cfg, code, redirect_uri)
    except Exception:
        return RedirectResponse(f"{back}?connect={provider}&result=exchange_failed", 302)
    if not token_response.get("access_token"):
        return RedirectResponse(f"{back}?connect={provider}&result=exchange_failed", 302)
    oauth_flow.store_grant(get_conn(), provider, token_response)
    return RedirectResponse(f"{back}?connect={provider}&result=authorized", 302)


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


# ------------------------------------------------------------- Phase 1 auth
# Supabase-backed companies/memberships/invites. Scope note: the demo
# workspace endpoints above stay public in Phase 1 (they serve labelled
# SAMPLE/SIMULATED data and the existing screens must not break).
# Company data endpoints (/api/me, members, invite) are fully scoped:
# verified JWT + membership + role checks on every call. Phase 2 ties
# each company's real dataset to its membership scope.


def _setup_required_response(missing: list[str]) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "status": "setup_required",
            "missing_env": missing,
            "detail": (
                "Supabase auth is not configured on this deployment. "
                f"Set {', '.join(missing)} to enable sign-in and invites. "
                "See DEPLOY.md section G."
            ),
        },
    )


@app.get("/api/auth/status")
def auth_status() -> dict:
    missing = auth_flow.missing_env(settings)
    return {"configured": not missing, "missing_env": missing}


def current_user(authorization: Optional[str] = Header(default=None)):
    """FastAPI dependency: verified Supabase user or honest failure."""
    missing = auth_flow.missing_env(settings)
    if missing:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "setup_required",
                "missing_env": missing,
                "detail": "Supabase auth is not configured. See DEPLOY.md section G.",
            },
        )
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token.")
    try:
        return auth_flow.verify_token(settings, authorization.split(" ", 1)[1].strip())
    except auth_flow.AuthError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e


@app.get("/api/me")
def me(user=Depends(current_user)) -> dict:
    """Signed-in user + their company memberships (invites auto-link)."""
    try:
        return auth_flow.me_payload(settings, user)
    except auth_flow.SupabaseUpstreamError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


@app.get("/api/companies/{company_id}/members")
def company_members(company_id: str, user=Depends(current_user)) -> dict:
    try:
        return {"members": auth_flow.list_members(settings, user, company_id)}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except auth_flow.SupabaseUpstreamError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e


class InviteRequest(BaseModel):
    email: str
    role: str = "analyst"


@app.post("/api/companies/{company_id}/invite")
def company_invite(
    company_id: str, body: InviteRequest, user=Depends(current_user)
) -> dict:
    """Invite a real person by email (growth_leader/admin only).

    Sends the Supabase Auth invite email and records the membership.
    Unconfigured deployments get 503 setup_required from current_user —
    never a fake 'invited' success.
    """
    try:
        return auth_flow.invite_member(
            settings, user, company_id, body.email, body.role
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except auth_flow.SupabaseUpstreamError as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
