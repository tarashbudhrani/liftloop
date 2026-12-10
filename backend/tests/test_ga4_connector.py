"""GA4 connector tests against recorded-schema responses.

The fixture rows match the real GA4 BigQuery export schema/aggregate shape
(event_date 'YYYYMMDD', source, medium, region full name, revenue_usd).
They are test fixtures, not a live pull — the live pull needs a GCP project.
"""

import pytest

from app.connectors.ga4_bigquery import (
    ConnectorDataError,
    ConnectorNotConfigured,
    GoogleBigQueryRunner,
    build_query,
    fetch_contract_rows,
    map_channel,
    map_state,
    transform_daily_rows,
)
from app.contract import validate_rows

# Recorded-schema daily aggregates (shape of the real query result).
RECORDED_DAILY = [
    {"event_date": "20201102", "source": "google", "medium": "cpc",
     "region": "California", "revenue_usd": 120.50, "purchase_events": 3},
    {"event_date": "20201103", "source": "google", "medium": "cpc",
     "region": "California", "revenue_usd": 80.00, "purchase_events": 2},
    {"event_date": "20201104", "source": "(direct)", "medium": "(none)",
     "region": "Texas", "revenue_usd": 45.25, "purchase_events": 1},
    {"event_date": "20201109", "source": "google", "medium": "organic",
     "region": "California", "revenue_usd": 60.00, "purchase_events": 2},
    {"event_date": "20201110", "source": "someblog", "medium": "referral",
     "region": "New York", "revenue_usd": 25.00, "purchase_events": 1},
]


class FakeRunner:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None

    def query(self, sql):
        self.sql = sql
        return self.rows


def test_query_targets_public_dataset_and_purchase_events():
    sql = build_query("bigquery-public-data.ga4_obfuscated_sample_ecommerce")
    assert "ga4_obfuscated_sample_ecommerce" in sql
    assert "event_name = 'purchase'" in sql
    assert "traffic_source.source" in sql
    assert "geo.region" in sql


def test_transform_aggregates_daily_to_weekly_contract():
    rows = transform_daily_rows(RECORDED_DAILY)
    by_key = {(str(r.week_start), r.channel, r.state): r for r in rows}
    # Nov 2 + Nov 3 2020 are in the week starting Monday Nov 2.
    ca_google = by_key[("2020-11-02", "google_search", "CA")]
    assert ca_google.sales == pytest.approx(200.50)
    assert ca_google.spend_usd is None  # no spend in this source, never faked
    assert ca_google.outcome_metric == "revenue_usd"
    assert ca_google.is_sample is False
    assert by_key[("2020-11-02", "direct", "TX")].sales == pytest.approx(45.25)
    assert by_key[("2020-11-09", "organic_search", "CA")].sales == pytest.approx(60.0)
    assert by_key[("2020-11-09", "referral", "NY")].sales == pytest.approx(25.0)
    assert validate_rows(rows).is_valid


def test_fetch_through_runner():
    runner = FakeRunner(RECORDED_DAILY)
    rows = fetch_contract_rows(runner, "bigquery-public-data.ga4_obfuscated_sample_ecommerce")
    assert len(rows) == 4
    assert runner.sql is not None and "events_*" in runner.sql


def test_channel_mapping_and_unmapped_visibility():
    assert map_channel("google", "cpc") == "google_search"
    assert map_channel("facebook", "cpc") == "meta"
    assert map_channel("newsletter", "email") == "email"
    # Unknown combinations stay visible so validation flags them.
    assert map_channel("weirdsource", "banner").startswith("unmapped:")


def test_state_mapping():
    assert map_state("California") == "CA"
    assert map_state("New York") == "NY"
    assert map_state("(not set)") == "(not set)"  # flagged downstream, not hidden
    assert map_state(None) == "(not set)"


def test_not_configured_without_gcp_project():
    with pytest.raises(ConnectorNotConfigured) as exc:
        GoogleBigQueryRunner(project=None)
    assert "No live data has been pulled" in str(exc.value)


# ---- messy-data cases: clear errors, never crashes or silent wrong data ----

def test_empty_result_is_clear_error():
    with pytest.raises(ConnectorDataError, match="zero daily rows"):
        transform_daily_rows([])


def test_all_null_revenue_is_clear_error():
    bad = [dict(RECORDED_DAILY[0], revenue_usd=None)]
    with pytest.raises(ConnectorDataError, match="null"):
        transform_daily_rows(bad)


def test_mixed_null_revenue_rows_skipped_and_counted():
    # Real GA4 public data contains purchase rows with null revenue.
    # They must be skipped and counted, never faked as zero.
    stats: dict = {}
    rows = transform_daily_rows(
        RECORDED_DAILY + [dict(RECORDED_DAILY[0], revenue_usd=None)],
        stats=stats,
    )
    assert stats["skipped_null_revenue_rows"] == 1
    assert stats["daily_rows_received"] == len(RECORDED_DAILY) + 1
    assert rows  # usable rows still produced


def test_negative_revenue_is_clear_error():
    bad = [dict(RECORDED_DAILY[0], revenue_usd=-10)]
    with pytest.raises(ConnectorDataError, match="negative"):
        transform_daily_rows(bad)


def test_bad_date_is_clear_error():
    bad = [dict(RECORDED_DAILY[0], event_date="not-a-date")]
    with pytest.raises(ConnectorDataError, match="event_date"):
        transform_daily_rows(bad)


def test_non_numeric_revenue_is_clear_error():
    bad = [dict(RECORDED_DAILY[0], revenue_usd="lots")]
    with pytest.raises(ConnectorDataError, match="not numeric"):
        transform_daily_rows(bad)


def test_unknown_region_surfaces_as_validation_warning():
    rows = transform_daily_rows([dict(RECORDED_DAILY[0], region="(not set)")])
    report = validate_rows(rows)
    assert any(i.code == "unknown_state" for i in report.warnings)
