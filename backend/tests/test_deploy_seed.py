"""Fresh-deploy seeding: SAMPLE + SIMULATED auto-seed, idempotent restarts.

Simulates a Render free-tier deploy: brand-new empty SQLite DB, no env
credentials. The demo must work immediately, GA4 REAL must NOT be faked,
and a restart must not duplicate workspaces or rows.
"""

from __future__ import annotations

from app.db import connect, list_workspaces
from app.seed import seed_all, seed_simulated_workspace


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
