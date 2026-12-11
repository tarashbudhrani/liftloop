"""Day 3 MMM tests: preparation, refusal honesty, result contract, storage.

No MCMC runs in the test suite — a real fit takes minutes on CPU and is
verified via the CLI (python -m app.fit_mmm) with runtimes/diagnostics
recorded in the Day 3 report. Here the engine interface is exercised
with a fake engine, and preparation/diagnostics/storage/API states are
tested directly.
"""

from datetime import date, timedelta

import pytest

from app.contract import ContractRow
from app.db import connect, latest_model_run, record_model_run
from app.mmm.engine import (
    ChannelEstimate,
    Diagnostics,
    FitConfig,
    FitResult,
    NotFittableError,
    diagnostics_verdict,
)
from app.mmm.prepare import prepare_national_weekly

START = date(2024, 1, 1)


def row(week, channel="meta", state="CA", spend=1000.0, sales=100.0, **kw):
    return ContractRow(
        week_start=START + timedelta(weeks=week),
        channel=channel,
        state=state,
        spend_usd=spend,
        sales=sales,
        outcome_metric=kw.get("outcome_metric", "signups"),
        source=kw.get("source", "test"),
        is_sample=True,
    )


def clean_rows(weeks=40):
    rows = []
    for w in range(weeks):
        for ch, spend in (("meta", 1000.0), ("podcast", 500.0)):
            for st in ("CA", "TX"):
                rows.append(row(w, ch, st, spend=spend, sales=100.0))
    return rows


def test_prepare_aggregates_national_weekly():
    p = prepare_national_weekly(clean_rows())
    assert len(p.weeks) == 40
    assert p.channels == ["meta", "podcast"]
    assert p.spend["meta"][0] == 2000.0  # CA + TX
    assert p.outcome[0] == 400.0  # 2 channels x 2 states x 100
    assert p.report["weeks_in_fit"] == 40
    assert p.report["absent_channel_week_cells_treated_as_zero_spend"] == 0


def test_prepare_counts_messy_exclusions():
    rows = clean_rows()
    rows.append(row(0, "meta", "NY", spend=None, sales=50.0))  # null spend
    rows.append(row(0, "meta", "NY", spend=10.0, sales=None))  # null sales
    rows.append(row(1, "podcast", "NY", spend=10.0, sales=-25.0))  # refund
    rows = [r for r in rows if not (r.channel == "podcast" and r.week_start == START + timedelta(weeks=5))]
    p = prepare_national_weekly(rows)
    assert p.report["null_spend_rows_excluded"] == 1
    assert p.report["null_sales_rows_excluded"] == 1
    assert p.report["negative_sales_rows_excluded"] == 1
    # Podcast week 5 absent entirely -> $0 spend, counted, not hidden.
    assert p.spend["podcast"][5] == 0.0
    assert p.report["absent_channel_week_cells_treated_as_zero_spend"] >= 1
    # Negative sales did not drag the week-1 outcome below the clean sum.
    assert p.outcome[1] >= 400.0


def test_prepare_refuses_revenue_only_workspace():
    rows = [row(w, "direct", "CA", spend=None, sales=500.0, outcome_metric="revenue_usd")
            for w in range(40)]
    with pytest.raises(NotFittableError, match="no ad spend"):
        prepare_national_weekly(rows)


def test_prepare_refuses_too_few_weeks():
    with pytest.raises(NotFittableError, match="at least 26"):
        prepare_national_weekly(clean_rows(weeks=10))


def test_prepare_refuses_empty():
    with pytest.raises(NotFittableError):
        prepare_national_weekly([])


def test_diagnostics_verdict_thresholds():
    assert diagnostics_verdict(1.001, 2000, 0)[0] == "converged"
    assert diagnostics_verdict(1.03, 2000, 0)[0] == "warning"
    assert diagnostics_verdict(1.20, 2000, 0)[0] == "poor"
    assert diagnostics_verdict(1.001, 100, 0)[0] == "warning"  # low ESS
    assert diagnostics_verdict(1.001, 2000, 7)[0] == "warning"  # divergences
    assert diagnostics_verdict(None, None, 0)[0] == "warning"


def fake_result() -> FitResult:
    return FitResult(
        engine="fake",
        engine_version="0",
        config=FitConfig(),
        outcome_metric="signups",
        week_start="2024-01-01",
        week_end="2024-10-07",
        week_count=40,
        total_outcome=16000.0,
        baseline_median=9000.0,
        baseline_range_low=8000.0,
        baseline_range_high=10000.0,
        channels=[
            ChannelEstimate(
                channel="meta", total_spend_usd=80000.0,
                estimate_median=5000.0, estimate_mean=5100.0,
                range_low=3000.0, range_high=7500.0,
                share_of_outcome_median=0.3125,
                outcome_per_dollar_median=0.0625,
                cost_per_outcome_median=16.0,
            )
        ],
        diagnostics=Diagnostics(1.001, 2000.0, 0, "converged", ["ok"]),
        runtime_seconds=12.3,
        preparation={"weeks_in_fit": 40},
    )


def test_result_serialization_carries_range_and_doubt():
    d = fake_result().to_dict()
    ch = d["channels"][0]
    assert ch["range_low"] < ch["estimate_median"] < ch["range_high"]
    assert ch["relative_range_width"] == pytest.approx(0.9)
    assert d["baseline"]["share_of_outcome_median"] == pytest.approx(0.5625)
    assert d["diagnostics"]["verdict"] == "converged"


def test_model_run_storage_roundtrip():
    conn = connect(":memory:")
    conn.execute(
        "INSERT INTO workspaces (name, kind, source_label, is_sample) "
        "VALUES ('T', 'trial_sample', 'SAMPLE', 1)"
    )
    conn.commit()
    assert latest_model_run(conn, 1) is None
    run_id = record_model_run(conn, 1, "2026-12-10T00:00:00+00:00", fake_result().to_dict())
    run = latest_model_run(conn, 1)
    assert run["run_id"] == run_id
    assert run["result"]["channels"][0]["channel"] == "meta"
    assert run["result"]["diagnostics"]["verdict"] == "converged"


@pytest.fixture(scope="module")
def client():
    import os
    import tempfile

    from fastapi.testclient import TestClient

    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["AGENT_DB_PATH"] = path
    import importlib

    import app.config as config
    import app.main as main

    importlib.reload(config)
    main.settings = config.settings
    main._conn = None
    with TestClient(main.app) as c:
        yield c, main
    os.unlink(path)


def test_channel_truth_fresh_deploy_seeded_demo_run(client):
    """Fresh DB: SAMPLE/SIMULATED Channel Truth serves the pre-computed
    Day 3 demo run (labelled origin), not 'not_fitted' — the free-tier
    host cannot run MCMC."""
    c, _ = client
    workspaces = c.get("/api/workspaces").json()["workspaces"]
    by_kind = {w["kind"]: w for w in workspaces}
    for kind in ("trial_sample", "simulated"):
        r = c.get(f"/api/workspaces/{by_kind[kind]['id']}/channel-truth")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "fitted"
        assert body["run"]["origin"] == "precomputed_demo_seed"
        assert body["run"]["fitted_at"].startswith("2026-12-11")
        channels = {ch["channel"]: ch for ch in body["run"]["result"]["channels"]}
        assert "podcast" in channels and "tiktok" in channels
        for ch in channels.values():
            assert ch["range_low"] < ch["estimate_median"] < ch["range_high"]


def test_channel_truth_not_fittable_and_fitted_states(client):
    c, main = client
    from app.db import get_or_create_connected_workspace, insert_rows, record_model_run

    conn = main.get_conn()
    wid = get_or_create_connected_workspace(conn, "GA4-like (test)", "REAL revenue only")
    insert_rows(conn, wid, [
        ContractRow(
            week_start=START + timedelta(weeks=w), channel="direct", state="CA",
            spend_usd=None, sales=500.0, outcome_metric="revenue_usd",
            source="test", is_sample=False,
        )
        for w in range(40)
    ])
    body = c.get(f"/api/workspaces/{wid}/channel-truth").json()
    assert body["status"] == "not_fittable"
    assert "no ad spend" in body["reason"]

    sample_id = c.get("/api/workspaces").json()["workspaces"][0]["id"]
    record_model_run(conn, sample_id, "2026-12-10T00:00:00+00:00", fake_result().to_dict())
    body = c.get(f"/api/workspaces/{sample_id}/channel-truth").json()
    assert body["status"] == "fitted"
    assert body["run"]["result"]["channels"][0]["range_high"] == 7500.0
