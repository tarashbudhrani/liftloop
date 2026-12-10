"""Google Ads API connector: fixture-tested transforms, honest status.

Fixtures match the real searchStream REST shape (camelCase, costMicros as
string, geo segment as geoTargetConstants resource name). Criterion ids in
fixtures are identifiers only; the name mapping is supplied explicitly, as
production code resolves it via geo_target_constant.
"""

from datetime import date

import pytest

from app.connectors.errors import ConnectorDataError, ConnectorNotConfigured
from app.connectors.google_ads import (
    GoogleAdsClient,
    build_gaql,
    build_geo_resolve_gaql,
    transform_result_rows,
)
from app.contract import validate_rows

GEO_NAMES = {
    "geoTargetConstants/1001": "California,United States",
    "geoTargetConstants/1002": "Texas,United States",
}

RECORDED_RESULTS = [
    {"segments": {"date": "2026-11-02", "geoTargetState": "geoTargetConstants/1001"},
     "metrics": {"costMicros": "100500000", "impressions": "10000", "clicks": "250"}},
    {"segments": {"date": "2026-11-03", "geoTargetState": "geoTargetConstants/1001"},
     "metrics": {"costMicros": "50250000", "impressions": "5000", "clicks": "120"}},
    {"segments": {"date": "2026-11-04", "geoTargetState": "geoTargetConstants/1002"},
     "metrics": {"costMicros": "80000000", "impressions": "8000", "clicks": "200"}},
    {"segments": {"date": "2026-11-09", "geoTargetState": "geoTargetConstants/1001"},
     "metrics": {"costMicros": "200000000", "impressions": "20000", "clicks": "500"}},
]


def test_transform_converts_micros_and_aggregates_weekly():
    rows = transform_result_rows(RECORDED_RESULTS, geo_names=GEO_NAMES)
    by_key = {(r.week_start.isoformat(), r.state): r for r in rows}
    assert by_key[("2026-11-02", "CA")].spend_usd == pytest.approx(150.75)
    assert by_key[("2026-11-02", "TX")].spend_usd == pytest.approx(80.00)
    assert by_key[("2026-11-09", "CA")].spend_usd == pytest.approx(200.00)
    for r in rows:
        assert r.channel == "google_search"
        assert r.sales is None
        assert r.outcome_metric == "spend_only"
        assert r.is_sample is False
    assert validate_rows(rows).is_valid


def test_gaql_shape_spend_only():
    q = build_gaql(date(2026, 11, 2), date(2026, 11, 29))
    assert "FROM geographic_view" in q
    assert "segments.geo_target_state" in q
    assert "metrics.cost_micros" in q
    assert "BETWEEN '2026-11-02' AND '2026-11-29'" in q
    # Claimed conversions deliberately never selected.
    assert "conversions" not in q


def test_geo_resolve_gaql_shape():
    q = build_geo_resolve_gaql(["geoTargetConstants/1001"])
    assert "FROM geo_target_constant" in q
    assert "canonical_name" in q
    assert "'geoTargetConstants/1001'" in q


def test_not_configured_raises_typed_error():
    with pytest.raises(ConnectorNotConfigured, match="developer token"):
        GoogleAdsClient(developer_token=None, customer_id=None)
    with pytest.raises(ConnectorNotConfigured):
        GoogleAdsClient(developer_token="tok", customer_id=None)


def test_client_search_stream_and_geo_resolution_with_fixture_transport():
    calls = []

    def transport(url, headers, body):
        calls.append((url, headers, body))
        if "geographic_view" in body["query"]:
            return [{"results": RECORDED_RESULTS[:2]}, {"results": RECORDED_RESULTS[2:]}]
        return [{"results": [
            {"geoTargetConstant": {"resourceName": k, "canonicalName": v,
                                   "name": v.split(",")[0]}}
            for k, v in GEO_NAMES.items()
        ]}]

    client = GoogleAdsClient("devtok", "123-456-7890", access_token="oauth",
                             transport=transport)
    rows = client.fetch_contract_rows(date(2026, 11, 2), date(2026, 11, 29))
    assert sum(r.spend_usd for r in rows) == pytest.approx(430.75)
    assert {r.state for r in rows} == {"CA", "TX"}
    # Headers + customer id formatting as the real API expects.
    url, headers, _ = calls[0]
    assert "/customers/1234567890/googleAds:searchStream" in url
    assert headers["developer-token"] == "devtok"
    assert headers["Authorization"] == "Bearer oauth"


def test_api_error_is_clear():
    client = GoogleAdsClient(
        "devtok", "1234567890",
        transport=lambda url, headers, body: {"error": {"message": "Developer token not approved"}},
    )
    with pytest.raises(ConnectorDataError, match="not approved"):
        client.fetch_contract_rows(date(2026, 11, 2), date(2026, 11, 29))


def test_null_cost_rows_skipped_and_counted():
    stats = {}
    bad = {"segments": {"date": "2026-11-02", "geoTargetState": "geoTargetConstants/1001"},
           "metrics": {"costMicros": None}}
    rows = transform_result_rows(RECORDED_RESULTS + [bad], geo_names=GEO_NAMES, stats=stats)
    assert stats["skipped_null_cost_rows"] == 1
    assert stats["daily_rows_received"] == len(RECORDED_RESULTS) + 1
    assert rows


def test_all_null_cost_and_empty_are_errors():
    bad = {"segments": {"date": "2026-11-02", "geoTargetState": "geoTargetConstants/1001"},
           "metrics": {"costMicros": None}}
    with pytest.raises(ConnectorDataError, match="null-cost"):
        transform_result_rows([bad], geo_names=GEO_NAMES)
    with pytest.raises(ConnectorDataError, match="zero rows"):
        transform_result_rows([], geo_names=GEO_NAMES)


def test_negative_non_numeric_cost_and_bad_date_are_errors():
    def row(**kw):
        base = {"segments": {"date": "2026-11-02",
                             "geoTargetState": "geoTargetConstants/1001"},
                "metrics": {"costMicros": "1000000"}}
        base["segments"].update(kw.pop("segments", {}))
        base["metrics"].update(kw.pop("metrics", {}))
        return base

    with pytest.raises(ConnectorDataError, match="negative"):
        transform_result_rows([row(metrics={"costMicros": "-5"})], geo_names=GEO_NAMES)
    with pytest.raises(ConnectorDataError, match="not an integer"):
        transform_result_rows([row(metrics={"costMicros": "lots"})], geo_names=GEO_NAMES)
    with pytest.raises(ConnectorDataError, match="segments.date"):
        transform_result_rows([row(segments={"date": "nope"})], geo_names=GEO_NAMES)
    with pytest.raises(ConnectorDataError, match="unexpected shape"):
        transform_result_rows([{"segments": {}}], geo_names=GEO_NAMES)


def test_unresolved_geo_stays_visible_and_warns():
    rows = transform_result_rows(RECORDED_RESULTS[:1], geo_names={})
    assert rows[0].state == "geoTargetConstants/1001"  # never guessed
    codes = {i.code for i in validate_rows(rows).warnings}
    assert "unknown_state" in codes
