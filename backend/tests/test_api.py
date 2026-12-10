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
    assert len(workspaces) == 1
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
