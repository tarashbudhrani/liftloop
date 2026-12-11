"""Tests for tools/generate_realistic_data.py (SIMULATED-REALISTIC test data).

The generator is test tooling, not model code: it produces messy data from
a known ground-truth recipe so the system can be tested against realistic
mess. These tests prove determinism, that the messiness features are
actually present, that platform claims exceed truth, and that the
SIMULATED workspace labelling/separation invariants hold.
"""

from __future__ import annotations

import importlib.util
import os
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location(
    "generate_realistic_data",
    os.path.join(REPO_ROOT, "tools", "generate_realistic_data.py"),
)
gen = importlib.util.module_from_spec(_spec)
sys.modules["generate_realistic_data"] = gen
_spec.loader.exec_module(gen)


@pytest.fixture(scope="module")
def result():
    return gen.generate(seed=7, weeks=104, messiness=2)


def test_deterministic_per_seed(result):
    again = gen.generate(seed=7, weeks=104, messiness=2)
    assert again["clean_rows"] == result["clean_rows"]
    assert again["raw_rows"] == result["raw_rows"]
    other = gen.generate(seed=8, weeks=104, messiness=2)
    assert other["clean_rows"] != result["clean_rows"]


def test_messiness_zero_is_clean():
    r = gen.generate(seed=7, weeks=104, messiness=0)
    assert r["messiness_counts"] == {}
    assert all(row["spend_usd"] is not None and row["sales"] is not None
               for row in r["clean_rows"])
    assert all(row["sales"] >= 0 for row in r["clean_rows"])
    assert len(r["raw_rows"]) == len(r["clean_rows"])


def test_messiness_features_present_at_realistic_rates(result):
    counts = result["messiness_counts"]
    n = len(result["clean_rows"])
    assert counts["missing_rows_dropped"] > 50
    assert counts["duplicate_rows"] > 20
    assert counts["null_spend_cells"] > 20
    assert counts["null_sales_cells"] > 20
    assert counts["negative_refund_rows"] >= 5
    assert counts["channel_name_variants"] > n * 0.3
    assert counts["state_name_variants"] > n * 0.3
    assert counts["date_format_variants"] > n * 0.3
    assert counts["week_ending_sunday_dates"] > 100
    # Features are actually in the data, not just counted.
    assert any(r["spend_usd"] is None for r in result["clean_rows"])
    assert any(r["sales"] is not None and r["sales"] < 0
               for r in result["clean_rows"])
    raw_channels = {r["channel"] for r in result["raw_rows"]}
    assert {"Meta", "Facebook", "meta_ads"} & raw_channels
    raw_states = {r["state"] for r in result["raw_rows"]}
    assert {"California", "Calif."} & raw_states
    assert len(result["raw_rows"]) == n + counts["duplicate_rows"]


def test_feature_toggles_disable_mess():
    r = gen.generate(seed=7, weeks=52, messiness=2,
                     disabled_features=frozenset({"duplicate", "negative"}))
    assert "duplicate_rows" not in r["messiness_counts"]
    assert "negative_refund_rows" not in r["messiness_counts"]


def test_claimed_exceeds_true_per_channel(result):
    gt = result["ground_truth"]
    for ch, inflation in gt["claimed_inflation_vs_true"].items():
        assert 1.3 <= inflation <= 3.3, ch
        assert (gt["platform_claimed_total_signups_claimed_not_truth"][ch]
                > gt["true_total_incremental_signups"][ch])


def test_ground_truth_reconciles_with_observed(result):
    gt = result["ground_truth"]
    expected = gt["true_baseline_total_signups"] + sum(
        gt["true_total_incremental_signups"].values())
    observed = gt["observed_total_signups_before_messiness"]
    # Noise/shocks/viral/competitor move the total, but not wildly.
    assert abs(observed - expected) / expected < 0.15
    # Weak tiktok truly contributes less than strong podcast despite
    # spending roughly double.
    assert (gt["true_total_incremental_signups"]["tiktok"]
            < gt["true_total_incremental_signups"]["podcast"])


def test_cold_start_pause_and_collinearity(result):
    rows = result["clean_rows"]
    cold_week = (gen.START + timedelta(weeks=gen.COLD_START_WEEK)).isoformat()
    assert all(r["week_start"] >= cold_week for r in rows
               if r["channel"] == gen.COLD_START_CHANNEL)
    assert any(r["channel"] == gen.COLD_START_CHANNEL for r in rows)
    pause = {(gen.START + timedelta(weeks=w)).isoformat()
             for w in range(gen.PAUSE_WEEKS[0], gen.PAUSE_WEEKS[1])}
    podcast_pause = [r for r in rows if r["channel"] == "podcast"
                     and r["week_start"] in pause and r["spend_usd"] is not None]
    assert podcast_pause and all(r["spend_usd"] == 0 for r in podcast_pause)
    # Meta/Google weekly spend is strongly correlated (collinearity trap);
    # an unrelated pair is not.
    weekly: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        if r["spend_usd"]:
            weekly[r["week_start"]][r["channel"]] += r["spend_usd"]
    weeks = sorted(weekly)
    corr = lambda a, b: statistics.correlation(
        [weekly[w][a] for w in weeks], [weekly[w][b] for w in weeks])
    assert corr("meta", "google_search") > 0.8
    assert abs(corr("meta", "tiktok")) < 0.5


def test_validation_catches_the_mess(result):
    summary = gen.validation_summary(result["clean_rows"], result["raw_rows"])
    assert summary is not None
    clean_err = summary["clean"]["error_counts_by_code"]
    assert clean_err.get("negative_sales", 0) >= 5
    assert summary["clean"]["warning_counts_by_code"].get("missing_weeks", 0) > 0
    raw_err = summary["raw_naive_parse"]["error_counts_by_code"]
    raw_warn = summary["raw_naive_parse"]["warning_counts_by_code"]
    assert raw_err.get("duplicate", 0) > 20
    assert raw_err.get("week_not_monday", 0) > 100
    assert raw_warn.get("unknown_channel", 0) >= 10
    assert raw_warn.get("unknown_state", 0) >= 10


def test_labelling_everywhere(result):
    assert all(r["data_label"] == "SIMULATED-REALISTIC"
               for r in result["clean_rows"] + result["raw_rows"])
    assert all(r["is_sample"] for r in result["clean_rows"])
    assert "SIMULATED" in result["ground_truth"]["label"]


def test_simulated_workspace_loading_and_separation(tmp_path):
    from app.contract import ContractRow
    from app.db import (connect, get_or_create_simulated_workspace,
                        list_workspaces, replace_workspace_rows)

    db = str(tmp_path / "test.db")
    loaded = gen.load_workspace(
        gen.generate(seed=3, weeks=30, messiness=1)["clean_rows"], db_path=db)
    conn = connect(db)
    ws = next(w for w in list_workspaces(conn)
              if w["id"] == loaded["workspace_id"])
    assert ws["kind"] == "simulated"
    assert ws["is_sample"] is True
    assert "SIMULATED" in ws["name"] and "SIMULATED" in ws["source_label"]
    assert ws["row_count"] == loaded["rows_stored"] > 0
    # Real rows can never enter the simulated workspace.
    real_row = ContractRow(week_start=date(2024, 1, 1), channel="meta",
                           state="CA", spend_usd=100.0, sales=10.0,
                           source="real_feed", is_sample=False)
    with pytest.raises(ValueError, match="strictly separate"):
        replace_workspace_rows(conn, ws["id"], [real_row])
    # Idempotent get-or-create by name.
    assert get_or_create_simulated_workspace(
        conn, ws["name"], ws["source_label"]) == ws["id"]


def test_old_schema_db_migrates_to_simulated_kind(tmp_path):
    """A Day 1/2 DB (kind CHECK without 'simulated') migrates, data kept."""
    import sqlite3

    from app.db import connect, get_or_create_simulated_workspace, list_workspaces

    db = str(tmp_path / "old.db")
    old = sqlite3.connect(db)
    old.executescript(
        """
        CREATE TABLE workspaces (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('trial_sample', 'connected')),
            source_label TEXT NOT NULL,
            is_sample INTEGER NOT NULL DEFAULT 0
        );
        INSERT INTO workspaces VALUES (1, 'Sample Company (trial)',
            'trial_sample', 'SAMPLE', 1);
        INSERT INTO workspaces VALUES (2, 'GA4 (connected)',
            'connected', 'REAL', 0);
        """
    )
    old.commit()
    old.close()
    conn = connect(db)
    kinds = {w["id"]: w["kind"] for w in list_workspaces(conn)}
    assert kinds == {1: "trial_sample", 2: "connected"}
    new_id = get_or_create_simulated_workspace(conn, "Sim (SIMULATED)", "SIMULATED")
    assert new_id == 3
