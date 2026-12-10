"""Day 2: GA4 connected workspace loading, separation, honest statuses."""

import sqlite3

import pytest

from app.config import Settings
from app.connectors.registry import list_connector_statuses
from app.db import (
    connect,
    fetch_rows,
    latest_pull,
    list_workspaces,
    replace_workspace_rows,
    seed_trial_workspace,
)
from app.ga4_workspace import GA4_WORKSPACE_NAME, load_ga4_workspace
from tests.test_ga4_connector import RECORDED_DAILY


class FakeRunner:
    """Recorded-schema GA4 daily rows, incl. one null-revenue row."""

    def query(self, sql):
        assert "events_*" in sql
        return RECORDED_DAILY + [dict(RECORDED_DAILY[0], revenue_usd=None)]


@pytest.fixture()
def conn():
    c = connect(":memory:")
    seed_trial_workspace(c)
    yield c
    c.close()


def test_ga4_pull_loads_separate_real_workspace(conn):
    result = load_ga4_workspace(conn, FakeRunner(), "bigquery-public-data.x")
    assert result["rows_stored"] > 0
    assert result["stats"]["skipped_null_revenue_rows"] == 1

    workspaces = list_workspaces(conn)
    assert len(workspaces) == 2
    trial = next(w for w in workspaces if w["kind"] == "trial_sample")
    real = next(w for w in workspaces if w["kind"] == "connected")
    assert trial["is_sample"] is True and trial["row_count"] == 104 * 5 * 12
    assert real["is_sample"] is False
    assert real["name"] == GA4_WORKSPACE_NAME
    assert "REAL" in real["source_label"]

    real_rows = fetch_rows(conn, real["id"], limit=100000)
    assert real_rows and all(not r.is_sample for r in real_rows)
    assert all(r.spend_usd is None for r in real_rows)  # GA4: no spend, not zero
    trial_rows = fetch_rows(conn, trial["id"], limit=10)
    assert all(r.is_sample for r in trial_rows)

    pull = latest_pull(conn, real["id"])
    assert pull["connector"] == "ga4_bigquery_merchandise_store"
    assert pull["stats"]["skipped_null_revenue_rows"] == 1
    assert pull["quality"]["is_sample"] is False


def test_repull_replaces_rows_not_duplicates(conn):
    load_ga4_workspace(conn, FakeRunner(), "bigquery-public-data.x")
    first = list_workspaces(conn)
    load_ga4_workspace(conn, FakeRunner(), "bigquery-public-data.x")
    second = list_workspaces(conn)
    assert [w["row_count"] for w in first] == [w["row_count"] for w in second]
    assert len(second) == 2  # same workspace reused


def test_sample_real_mixing_refused(conn):
    result = load_ga4_workspace(conn, FakeRunner(), "bigquery-public-data.x")
    trial_id = next(w["id"] for w in list_workspaces(conn) if w["is_sample"])
    sample_rows = fetch_rows(conn, trial_id, limit=5)
    with pytest.raises(ValueError, match="strictly separate"):
        replace_workspace_rows(conn, result["workspace_id"], sample_rows)


def _settings(**kw):
    base = dict(
        database_path=":memory:", gcp_project=None,
        meta_access_token=None, meta_ad_account_id=None,
        google_ads_developer_token=None, google_ads_customer_id=None,
        google_ads_login_customer_id=None,
    )
    base.update(kw)
    return Settings(**base)


def test_connector_statuses_honest_when_nothing_configured(conn):
    statuses = {c["id"]: c for c in list_connector_statuses(_settings(), conn)}
    assert statuses["sample_trial"]["status"] == "trial"
    assert statuses["ga4_bigquery"]["status"] == "pending_credentials"
    assert statuses["meta_ads"]["status"] == "pending_app_review"
    assert "App Review" in statuses["meta_ads"]["next_step"]
    assert statuses["google_ads"]["status"] == "pending_developer_token"
    assert "developer token" in statuses["google_ads"]["next_step"]
    # No fake connected states anywhere.
    assert all(c["status"] != "connected_live" for c in statuses.values())


def test_ga4_status_connected_live_only_after_real_pull(conn):
    configured = _settings(gcp_project="some-project")
    before = {c["id"]: c for c in list_connector_statuses(configured, conn)}
    assert before["ga4_bigquery"]["status"] == "configured_not_pulled"

    load_ga4_workspace(conn, FakeRunner(), "bigquery-public-data.x")
    after = {c["id"]: c for c in list_connector_statuses(configured, conn)}
    assert after["ga4_bigquery"]["status"] == "connected_live"
    assert after["ga4_bigquery"]["workspace"]["row_count"] > 0
    # Meta/Google remain honestly pending.
    assert after["meta_ads"]["status"] == "pending_app_review"
    assert after["google_ads"]["status"] == "pending_developer_token"


def test_sales_nullable_migration_preserves_day1_db(tmp_path):
    """A Day 1 DB (sales NOT NULL) migrates in place, data preserved."""
    path = str(tmp_path / "day1.db")
    raw = sqlite3.connect(path)
    raw.executescript(
        """
        CREATE TABLE workspaces (id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, kind TEXT NOT NULL, source_label TEXT NOT NULL,
            is_sample INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE contract_rows (id INTEGER PRIMARY KEY AUTOINCREMENT,
            workspace_id INTEGER NOT NULL, week_start TEXT NOT NULL,
            channel TEXT NOT NULL, state TEXT NOT NULL, spend_usd REAL,
            sales REAL NOT NULL, outcome_metric TEXT NOT NULL,
            source TEXT NOT NULL, is_sample INTEGER NOT NULL DEFAULT 0,
            UNIQUE (workspace_id, week_start, channel, state, source));
        INSERT INTO workspaces VALUES (1, 'w', 'connected', 'x', 0);
        INSERT INTO contract_rows VALUES
            (1, 1, '2026-11-02', 'meta', 'CA', 100.0, 5.0, 'signups', 't', 0);
        """
    )
    raw.commit()
    raw.close()

    conn = connect(path)
    rows = fetch_rows(conn, 1)
    assert len(rows) == 1 and rows[0].sales == 5.0
    # Spend-only row (sales NULL) now inserts fine.
    from datetime import date

    from app.contract import ContractRow

    replace_workspace_rows(conn, 1, [ContractRow(
        week_start=date(2026, 11, 2), channel="meta", state="CA",
        spend_usd=100.0, sales=None, outcome_metric="spend_only",
        source="meta_marketing_api", is_sample=False,
    )])
    assert fetch_rows(conn, 1)[0].sales is None
    conn.close()
