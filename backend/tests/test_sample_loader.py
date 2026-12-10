from app.contract import validate_rows
from app.db import connect, fetch_rows, list_workspaces, seed_trial_workspace
from app.sample_data import SAMPLE_WEEKS, generate_sample_rows


def test_sample_scale_and_labelling():
    rows, _ = generate_sample_rows()
    assert len(rows) == SAMPLE_WEEKS * 5 * 12  # 104 weeks x 5 channels x 12 states
    assert all(r.is_sample for r in rows)
    assert all(r.source == "sample_company_trial" for r in rows)
    assert {r.channel for r in rows} == {"meta", "google_search", "tiktok", "podcast", "email"}
    assert len({r.state for r in rows}) == 12
    assert len({r.week_start for r in rows}) == SAMPLE_WEEKS


def test_sample_passes_contract_validation_clean():
    rows, _ = generate_sample_rows()
    report = validate_rows(rows)
    assert report.is_valid, report.to_dict()
    assert report.warnings == [], report.to_dict()


def test_sample_is_deterministic():
    rows_a, gt_a = generate_sample_rows()
    rows_b, gt_b = generate_sample_rows()
    assert [r.model_dump() for r in rows_a] == [r.model_dump() for r in rows_b]
    assert gt_a == gt_b


def test_ground_truth_is_separate_and_sane():
    _, gt = generate_sample_rows()
    assert "SAMPLE" in gt["label"]
    # TikTok is deliberately weak vs podcast despite higher spend.
    assert (
        gt["true_avg_weekly_contribution_signups"]["podcast"]
        > gt["true_avg_weekly_contribution_signups"]["tiktok"]
    )
    assert gt["true_baseline_total_signups"] > 0
    assert gt["observed_total_signups"] > gt["true_baseline_total_signups"]


def test_podcast_pause_present_in_spend():
    rows, _ = generate_sample_rows()
    podcast = sorted(
        {(r.week_start) for r in rows if r.channel == "podcast" and r.spend_usd == 0.0}
    )
    assert len(podcast) == 4  # the 4-week host break


def test_seed_trial_workspace_idempotent_and_separate():
    conn = connect(":memory:")
    wid1 = seed_trial_workspace(conn)
    wid2 = seed_trial_workspace(conn)
    assert wid1 == wid2
    workspaces = list_workspaces(conn)
    assert len(workspaces) == 1
    assert workspaces[0]["kind"] == "trial_sample"
    assert workspaces[0]["is_sample"] is True
    assert "SAMPLE" in workspaces[0]["source_label"]
    rows = fetch_rows(conn, wid1, limit=100000)
    assert len(rows) == SAMPLE_WEEKS * 5 * 12
    assert all(r.is_sample for r in rows)
