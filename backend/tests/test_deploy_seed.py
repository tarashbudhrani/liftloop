"""Fresh-deploy seeding: SAMPLE + SIMULATED + retail companies.

Simulates a Render free-tier deploy: brand-new empty SQLite DB, no env
credentials. The demo must work immediately, GA4 REAL must NOT be faked,
the real Favorita/Walmart/Rossmann aggregates seed from the exported
seed files, and a restart must not duplicate workspaces or rows.
"""

from __future__ import annotations

import gzip
import json
import os

from app.db import (
    company_workspace,
    connect,
    fetch_rows,
    latest_model_run,
    list_workspaces,
    record_model_run,
)
from app.seed import (
    seed_all,
    seed_demo_model_runs,
    seed_retail_workspace,
    seed_simulated_workspace,
)

SEED_JSON = os.path.join(
    os.path.dirname(__file__), "..", "app", "seed_data", "model_runs.json"
)


def test_fresh_db_seeds_sample_and_simulated(tmp_path):
    conn = connect(str(tmp_path / "fresh.db"))
    seed_all(conn)
    workspaces = list_workspaces(conn)
    kinds = {w["kind"]: w for w in workspaces}
    # trial + simulated + Favorita (connected, company-bound); no fake GA4
    assert set(kinds) == {"trial_sample", "simulated", "connected"}
    assert kinds["trial_sample"]["row_count"] == 6240
    assert kinds["simulated"]["row_count"] > 5000
    assert kinds["simulated"]["is_sample"] is True
    assert "SIMULATED" in kinds["simulated"]["name"]
    conn.close()


def test_seeding_idempotent_on_restart(tmp_path):
    db = str(tmp_path / "restart.db")
    conn = connect(db)
    seed_all(conn)
    before = [(w["id"], w["kind"], w["row_count"]) for w in list_workspaces(conn)]
    conn.close()

    # Simulated restart: new connection, seed again.
    conn = connect(db)
    seed_all(conn)
    seed_simulated_workspace(conn)
    after = [(w["id"], w["kind"], w["row_count"]) for w in list_workspaces(conn)]
    assert after == before
    conn.close()


def _seeded_runs_by_kind():
    with open(SEED_JSON, encoding="utf-8") as f:
        payload = json.load(f)
    assert "Pre-computed demo" in payload["label"]
    return {r["workspace_kind"]: r for r in payload["runs"]}


def test_fresh_db_seeds_demo_model_runs_exactly(tmp_path):
    """Seeded Channel Truth numbers must equal the exported Day 3 fits."""
    conn = connect(str(tmp_path / "fresh.db"))
    seed_all(conn)
    expected = _seeded_runs_by_kind()
    assert set(expected) == {"trial_sample", "simulated"}
    for w in list_workspaces(conn):
        if w["kind"] == "connected":
            continue  # Favorita run covered by its own test below
        run = latest_model_run(conn, w["id"])
        assert run is not None, w
        assert run["origin"] == "precomputed_demo_seed"
        exp = expected[w["kind"]]
        assert run["fitted_at"] == exp["fitted_at"]
        assert run["runtime_seconds"] == exp["runtime_seconds"]
        assert run["result"] == exp["result"]  # exact, nothing altered
        for ch in run["result"]["channels"]:
            assert ch["range_low"] < ch["estimate_median"] < ch["range_high"]
    conn.close()


def test_demo_run_seeding_idempotent_and_never_overwrites_real_run(tmp_path):
    db = str(tmp_path / "restart.db")
    conn = connect(db)
    seed_all(conn)
    ids_before = {
        (w["kind"], w["company_slug"]):
            latest_model_run(conn, w["id"])["run_id"]
        for w in list_workspaces(conn)
    }
    seed_all(conn)
    seed_demo_model_runs(conn)
    ids_after = {
        (w["kind"], w["company_slug"]):
            latest_model_run(conn, w["id"])["run_id"]
        for w in list_workspaces(conn)
    }
    assert ids_after == ids_before  # restart: no duplicates

    # A newer real fit must survive re-seeding untouched.
    sample = next(w for w in list_workspaces(conn) if w["kind"] == "trial_sample")
    real_result = dict(_seeded_runs_by_kind()["trial_sample"]["result"])
    real_id = record_model_run(
        conn, sample["id"], "2027-01-01T00:00:00+00:00", real_result
    )
    seed_all(conn)
    latest = latest_model_run(conn, sample["id"])
    assert latest["run_id"] == real_id
    assert latest["origin"] == "fit_job"
    count = conn.execute(
        "SELECT COUNT(*) AS c FROM model_runs WHERE workspace_id = ?",
        (sample["id"],),
    ).fetchone()["c"]
    assert count == 2  # seeded demo + real fit, nothing extra
    conn.close()


RETAIL_SLUGS = ("favorita", "walmart", "rossmann")


def _retail_payload(slug):
    path = os.path.join(
        os.path.dirname(__file__), "..", "app", "seed_data",
        f"{slug}_seed.json.gz",
    )
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def test_fresh_db_seeds_real_retail_aggregates_and_runs(tmp_path):
    """Seeded retail numbers must equal the exported real aggregates."""
    conn = connect(str(tmp_path / "fresh.db"))
    seed_all(conn)
    for slug in RETAIL_SLUGS:
        payload = _retail_payload(slug)
        assert "REAL data" in payload["label"]
        assert "not redistributed" in payload["label"]
        ws = company_workspace(conn, slug)
        assert ws is not None, slug
        assert ws["is_sample"] is False
        assert ws["row_count"] == len(payload["rows"]) > 0
        rows = fetch_rows(conn, ws["id"], limit=1_000_000)
        assert len({r.week_start for r in rows}) == len(payload["weeks"])
        assert {r.channel for r in rows} == set(payload["channels"])
        assert {r.state for r in rows} == set(payload["states"])
        assert all(r.source == payload["source"] and not r.is_sample
                   for r in rows)
        # Totals survive seeding exactly (aggregates, nothing altered).
        assert abs(sum(r.sales for r in rows)
                   - sum(r[4] for r in payload["rows"])) < 0.01
        assert abs(sum(r.spend_usd for r in rows)
                   - sum(r[3] for r in payload["rows"])) < 0.01
        run = latest_model_run(conn, ws["id"])
        assert run is not None, slug
        assert run["origin"] == "precomputed_seed"
        assert run["fitted_at"] == payload["model_run"]["fitted_at"]
        assert run["result"] == payload["model_run"]["result"]
        # Idempotent: re-seeding duplicates neither rows nor runs.
        seed_retail_workspace(conn, slug)
        assert company_workspace(conn, slug)["row_count"] == ws["row_count"]
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM model_runs WHERE workspace_id = ?",
            (ws["id"],),
        ).fetchone()["c"]
        assert count == 1, slug
    seed_all(conn)
    assert len(list_workspaces(conn)) == 5  # trial+simulated+3 companies
    conn.close()
