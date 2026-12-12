import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    # Isolated temp DB so tests never touch dev data.
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["AGENT_DB_PATH"] = path
    # Import after env is set so settings pick up the temp path. Settings are
    # read at import time in app.config; reload to be safe.
    import importlib

    import app.config as config
    import app.main as main

    importlib.reload(config)
    main.settings = config.settings
    main._conn = None
    with TestClient(main.app) as c:
        yield c
    os.unlink(path)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_trial_workspace_listed_and_labelled_sample(client):
    r = client.get("/api/workspaces")
    assert r.status_code == 200
    workspaces = r.json()["workspaces"]
    # Fresh deploy auto-seeds SAMPLE + SIMULATED + real retail
    # aggregates (app/seed.py); the GA4 REAL workspace appears only
    # after a real pull, never faked. (Auth unconfigured here, so
    # company workspaces are visible in local-demo mode; with Supabase
    # configured they are members-only — see test_kaggle_retail.)
    assert [w["kind"] for w in workspaces] == [
        "trial_sample", "simulated",
        "connected", "connected", "connected"]
    assert [w["company_slug"] for w in workspaces[2:]] == [
        "favorita", "walmart", "rossmann"]
    assert all(w["is_sample"] is False for w in workspaces[2:])
    w = workspaces[0]
    assert w["kind"] == "trial_sample"
    assert w["is_sample"] is True
    assert "SAMPLE" in w["source_label"]
    assert w["row_count"] == 104 * 5 * 12


def test_contract_endpoint_serves_rows_and_quality(client):
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    r = client.get(f"/api/workspaces/{wid}/contract", params={"limit": 50})
    assert r.status_code == 200
    body = r.json()
    assert len(body["rows"]) == 50
    first = body["rows"][0]
    assert set(first) >= {"week_start", "channel", "state", "spend_usd", "sales", "is_sample"}
    assert first["is_sample"] is True
    assert body["quality"]["validation"]["is_valid"] is True


def test_contract_filter_by_channel(client):
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    r = client.get(
        f"/api/workspaces/{wid}/contract",
        params={"channel": "podcast", "limit": 20000},
    )
    rows = r.json()["rows"]
    assert rows and all(row["channel"] == "podcast" for row in rows)
    assert len(rows) == 104 * 12


def test_summary_computed_from_rows(client):
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    r = client.get(f"/api/workspaces/{wid}/summary")
    assert r.status_code == 200
    channels = {c["channel"]: c for c in r.json()["channels"]}
    assert set(channels) == {"meta", "google_search", "tiktok", "podcast", "email"}
    for c in channels.values():
        assert c["total_spend_usd"] > 0
        assert c["total_sales"] > 0
        assert c["week_count"] == 104
        assert c["state_count"] == 12


def test_unknown_workspace_404(client):
    assert client.get("/api/workspaces/99999/contract").status_code == 404
    assert client.get("/api/workspaces/99999/summary").status_code == 404


def test_ga4_status_honest_about_credentials(client):
    r = client.get("/api/connectors/ga4/status")
    assert r.status_code == 200
    body = r.json()
    # In the test environment no GCP project is configured.
    if not os.environ.get("GOOGLE_CLOUD_PROJECT"):
        assert body["configured"] is False
        assert body["live_pull_available"] is False
        assert "no live data" in body["detail"].lower()


def test_connectors_list_honest_statuses(client):
    r = client.get("/api/connectors")
    assert r.status_code == 200
    by_id = {c["id"]: c for c in r.json()["connectors"]}
    assert set(by_id) == {
        "sample_trial", "ga4_bigquery", "meta_ads", "google_ads",
        "kaggle_favorita", "kaggle_walmart", "kaggle_rossmann",
    }
    # All three retail companies' real aggregates are seeded.
    for slug in ("favorita", "walmart", "rossmann"):
        assert by_id[f"kaggle_{slug}"]["status"] == "connected_live"
    assert by_id["sample_trial"]["status"] == "trial"
    if not os.environ.get("META_ACCESS_TOKEN"):
        assert by_id["meta_ads"]["status"] == "pending_app_review"
        assert by_id["meta_ads"]["configured"] is False
    if not os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN"):
        assert by_id["google_ads"]["status"] == "pending_developer_token"
        assert by_id["google_ads"]["configured"] is False
    for c in by_id.values():
        assert c["next_step"]  # every connector names the human next step
        assert c["detail"]


def test_ga4_pull_not_configured_is_503_not_fake_success(client):
    if os.environ.get("GOOGLE_CLOUD_PROJECT"):
        pytest.skip("GCP project configured in this environment")
    r = client.post("/api/connectors/ga4/pull")
    assert r.status_code == 503
    assert "not configured" in r.json()["detail"].lower()


def test_summary_null_totals_never_fake_zero(client):
    # Sample workspace has both measures; totals are numbers, latest_pull null.
    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    body = client.get(f"/api/workspaces/{wid}/summary").json()
    assert body["latest_pull"] is None
    assert body["quality"]["rows_with_sales"] == body["quality"]["row_count"]


def test_summary_cache_invalidates_when_rows_change(client):
    """Cached summary must never outlive its data (fingerprint key)."""
    import app.main as main
    from app.contract import ContractRow
    from app.db import insert_rows
    from datetime import date

    wid = client.get("/api/workspaces").json()["workspaces"][0]["id"]
    before = client.get(f"/api/workspaces/{wid}/summary").json()
    meta_before = next(
        c for c in before["channels"] if c["channel"] == "meta"
    )["total_sales"]
    insert_rows(main.get_conn(), wid, [ContractRow(
        week_start=date(2026, 12, 7), channel="meta", state="CA",
        spend_usd=10.0, sales=12345.0, outcome_metric="signups",
        source="cache_test", is_sample=True,
    )])
    after = client.get(f"/api/workspaces/{wid}/summary").json()
    meta_after = next(
        c for c in after["channels"] if c["channel"] == "meta"
    )["total_sales"]
    assert meta_after == meta_before + 12345.0
    assert after["quality"]["row_count"] == before["quality"]["row_count"] + 1
