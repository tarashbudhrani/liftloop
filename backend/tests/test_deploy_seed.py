"""Fresh-deploy seeding: SAMPLE + SIMULATED auto-seed, idempotent restarts.

Simulates a Render free-tier deploy: brand-new empty SQLite DB, no env
credentials. The demo must work immediately, GA4 REAL must NOT be faked,
and a restart must not duplicate workspaces or rows.
"""

from __future__ import annotations

import json
import os

from app.db import connect, latest_model_run, list_workspaces, record_model_run
from app.seed import seed_all, seed_demo_model_runs, seed_simulated_workspace

SEED_JSON = os.path.join(
    os.path.dirname(__file__), "..", "app", "seed_data", "model_runs.json"
)


def test_fresh_db_seeds_sample_and_simulated(tmp_path):
    conn = connect(str(tmp_path / "fresh.db"))
    seed_all(conn)
    workspaces = list_workspaces(conn)
    kinds = {w["kind"]: w for w in workspaces}
    assert set(kinds) == {"trial_sample", "simulated"}  # no fake REAL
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
        w["kind"]: latest_model_run(conn, w["id"])["run_id"]
        for w in list_workspaces(conn)
    }
    seed_all(conn)
    seed_demo_model_runs(conn)
    ids_after = {
        w["kind"]: latest_model_run(conn, w["id"])["run_id"]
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
