from datetime import date, timedelta

import pytest
from pydantic import ValidationError

from app.contract import ContractRow, data_quality_report, monday_of, validate_rows

MON = date(2024, 1, 1)  # Monday


def row(**kw) -> ContractRow:
    base = dict(
        week_start=MON, channel="meta", state="CA",
        spend_usd=1000.0, sales=120.0, source="test", is_sample=False,
    )
    base.update(kw)
    return ContractRow(**base)


def codes(report, kind="errors"):
    return {i.code for i in getattr(report, kind)}


def test_valid_rows_pass():
    rows = [row(week_start=MON + timedelta(weeks=w)) for w in range(4)]
    report = validate_rows(rows)
    assert report.is_valid
    assert report.errors == [] and report.warnings == []


def test_negative_spend_is_error():
    report = validate_rows([row(spend_usd=-5.0)])
    assert not report.is_valid
    assert "negative_spend" in codes(report)


def test_negative_sales_is_error():
    report = validate_rows([row(sales=-1.0)])
    assert "negative_sales" in codes(report)


def test_none_spend_is_allowed_not_zero():
    # Sources without spend (GA4 revenue feed) must not be forced to fake 0.
    report = validate_rows([row(spend_usd=None)])
    assert report.is_valid


def test_missing_weeks_flagged_not_silent():
    rows = [row(week_start=MON), row(week_start=MON + timedelta(weeks=3))]
    report = validate_rows(rows)
    assert report.is_valid  # warning, not error
    assert "missing_weeks" in codes(report, "warnings")
    msg = next(i.message for i in report.warnings if i.code == "missing_weeks")
    assert "2 missing week" in msg


def test_unknown_channel_flagged():
    report = validate_rows([row(channel="snapchat_ads")])
    assert "unknown_channel" in codes(report, "warnings")


def test_unknown_state_flagged():
    report = validate_rows([row(state="XX")])
    assert "unknown_state" in codes(report, "warnings")


def test_duplicate_rows_are_error():
    report = validate_rows([row(), row()])
    assert "duplicate" in codes(report)


def test_non_monday_week_is_error():
    report = validate_rows([row(week_start=date(2024, 1, 3))])  # Wednesday
    assert "week_not_monday" in codes(report)


def test_empty_batch_is_error():
    report = validate_rows([])
    assert not report.is_valid
    assert "empty" in codes(report)


def test_mixed_sample_and_real_flagged():
    rows = [row(is_sample=True), row(week_start=MON + timedelta(weeks=1), is_sample=False)]
    report = validate_rows(rows)
    assert "mixed_sample_and_real" in codes(report, "warnings")


def test_null_sales_allowed_for_spend_only_sources():
    # Day 2: Meta/Google connectors are spend-only (we ignore platforms'
    # claimed sales), so sales=None is legitimate — never a fake zero.
    r = row(sales=None, outcome_metric="spend_only")
    assert r.sales is None
    assert validate_rows([r]).is_valid


def test_row_with_no_measures_is_error():
    report = validate_rows([row(spend_usd=None, sales=None)])
    assert "no_measures" in codes(report)


def test_empty_channel_rejected_by_schema():
    with pytest.raises(ValidationError):
        row(channel="  ")


def test_monday_of():
    assert monday_of(date(2024, 1, 3)) == date(2024, 1, 1)
    assert monday_of(date(2024, 1, 7)) == date(2024, 1, 1)  # Sunday
    assert monday_of(date(2024, 1, 8)) == date(2024, 1, 8)


def test_data_quality_report_shape():
    rows = [row(week_start=MON + timedelta(weeks=w), spend_usd=None) for w in range(3)]
    q = data_quality_report(rows)
    assert q["row_count"] == 3
    assert q["week_count"] == 3
    assert q["rows_without_spend"] == 3
    assert q["validation"]["is_valid"] is True
