"""Meta Marketing API connector: fixture-tested transforms, honest status.

Fixtures match the real Graph API insights response shape (numeric fields
as strings, region breakdown, date_start/date_stop, paging.next).
"""

from datetime import date

import pytest

from app.connectors.errors import ConnectorDataError, ConnectorNotConfigured
from app.connectors.meta_ads import (
    MetaAdsClient,
    build_insights_url,
    transform_insights_rows,
)
from app.contract import validate_rows

# Recorded-schema daily rows: CA Mon+Tue of week 2026-11-02, TX same week,
# CA next week. Spend strings, as the real API returns.
RECORDED_DAILY = [
    {"spend": "100.50", "impressions": "10000", "clicks": "250",
     "date_start": "2026-11-02", "date_stop": "2026-11-02", "region": "California"},
    {"spend": "50.25", "impressions": "5000", "clicks": "120",
     "date_start": "2026-11-03", "date_stop": "2026-11-03", "region": "California"},
    {"spend": "80.00", "impressions": "8000", "clicks": "200",
     "date_start": "2026-11-04", "date_stop": "2026-11-04", "region": "Texas"},
    {"spend": "200.00", "impressions": "20000", "clicks": "500",
     "date_start": "2026-11-09", "date_stop": "2026-11-09", "region": "California"},
]


def test_transform_aggregates_daily_to_weekly_contract_rows():
    rows = transform_insights_rows(RECORDED_DAILY)
    by_key = {(r.week_start.isoformat(), r.state): r for r in rows}
    assert by_key[("2026-11-02", "CA")].spend_usd == pytest.approx(150.75)
    assert by_key[("2026-11-02", "TX")].spend_usd == pytest.approx(80.00)
    assert by_key[("2026-11-09", "CA")].spend_usd == pytest.approx(200.00)
    for r in rows:
        assert r.channel == "meta"
        assert r.sales is None  # spend-only; claimed conversions never ingested
        assert r.outcome_metric == "spend_only"
        assert r.is_sample is False
    assert validate_rows(rows).is_valid


def test_insights_url_shape():
    url = build_insights_url("123456", "tok", date(2026, 11, 2), date(2026, 11, 29))
    assert "/v21.0/act_123456/insights?" in url
    assert "breakdowns=region" in url
    assert "time_increment=1" in url
    assert "fields=spend%2Cimpressions%2Cclicks" in url
    # Claimed conversions are deliberately never requested.
    assert "conversions" not in url and "actions" not in url


def test_not_configured_raises_typed_error():
    with pytest.raises(ConnectorNotConfigured, match="App Review"):
        MetaAdsClient(access_token=None, ad_account_id=None)
    with pytest.raises(ConnectorNotConfigured):
        MetaAdsClient(access_token="tok", ad_account_id=None)


def test_client_follows_pagination_with_fixture_transport():
    page1 = {"data": RECORDED_DAILY[:2],
             "paging": {"next": "https://graph.facebook.com/v21.0/next-page"}}
    page2 = {"data": RECORDED_DAILY[2:], "paging": {"cursors": {}}}
    seen = []

    def transport(url):
        seen.append(url)
        return page1 if len(seen) == 1 else page2

    client = MetaAdsClient("tok", "123456", transport=transport)
    rows = client.fetch_contract_rows(date(2026, 11, 2), date(2026, 11, 29))
    assert len(seen) == 2
    assert sum(r.spend_usd for r in rows) == pytest.approx(430.75)


def test_graph_api_error_is_clear():
    client = MetaAdsClient(
        "tok", "123456",
        transport=lambda url: {"error": {"message": "Invalid OAuth access token"}},
    )
    with pytest.raises(ConnectorDataError, match="Invalid OAuth"):
        client.fetch_daily_rows(date(2026, 11, 2), date(2026, 11, 29))


def test_null_spend_rows_skipped_and_counted():
    stats = {}
    rows = transform_insights_rows(
        RECORDED_DAILY + [dict(RECORDED_DAILY[0], spend=None)], stats=stats
    )
    assert stats["skipped_null_spend_rows"] == 1
    assert stats["daily_rows_received"] == len(RECORDED_DAILY) + 1
    assert rows


def test_all_null_spend_is_error():
    with pytest.raises(ConnectorDataError, match="null-spend"):
        transform_insights_rows([dict(RECORDED_DAILY[0], spend=None)])


def test_empty_result_is_error():
    with pytest.raises(ConnectorDataError, match="zero rows"):
        transform_insights_rows([])


def test_negative_and_non_numeric_spend_are_errors():
    with pytest.raises(ConnectorDataError, match="negative"):
        transform_insights_rows([dict(RECORDED_DAILY[0], spend="-5")])
    with pytest.raises(ConnectorDataError, match="not numeric"):
        transform_insights_rows([dict(RECORDED_DAILY[0], spend="lots")])


def test_bad_date_is_error():
    with pytest.raises(ConnectorDataError, match="date_start"):
        transform_insights_rows([dict(RECORDED_DAILY[0], date_start="not-a-date")])


def test_unknown_region_surfaces_as_validation_warning():
    rows = transform_insights_rows([dict(RECORDED_DAILY[0], region="Bavaria")])
    assert rows[0].state == "Bavaria"  # kept visible, never guessed
    codes = {i.code for i in validate_rows(rows).warnings}
    assert "unknown_state" in codes
