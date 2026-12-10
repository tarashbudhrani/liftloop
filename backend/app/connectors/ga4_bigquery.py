"""GA4 BigQuery connector — Google Merchandise Store public dataset.

Pulls purchase revenue by traffic source/medium x US state from
`bigquery-public-data.ga4_obfuscated_sample_ecommerce` and converts it into
contract rows (weekly, channel x state).

Honest limits (also in the README):
- This dataset is real event data from Google's own store, but obfuscated,
  ~3 months (Nov 2020–Jan 2021), and has NO ad spend. Rows therefore carry
  spend_usd=None (never a fake zero) and outcome_metric="revenue_usd".
- Running the query requires a Google Cloud project (free tier is enough).
  Without one, `fetch_contract_rows` raises ConnectorNotConfigured with
  setup instructions instead of pretending to pull live data.

The BigQuery client is behind a small protocol so transformation logic is
fully testable with recorded-schema responses.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from typing import Iterable, Mapping, Optional, Protocol

from ..contract import STATE_NAME_TO_CODE, ContractRow, monday_of
from .errors import ConnectorDataError, ConnectorNotConfigured

__all__ = [
    "SOURCE_NAME",
    "ConnectorDataError",
    "ConnectorNotConfigured",
    "GoogleBigQueryRunner",
    "build_query",
    "fetch_contract_rows",
    "map_channel",
    "map_state",
    "transform_daily_rows",
]

SOURCE_NAME = "ga4_bigquery_merchandise_store"


class BigQueryRunner(Protocol):
    def query(self, sql: str) -> list[Mapping[str, object]]:
        ...


# GA4 source/medium -> canonical contract channel. Anything unmapped keeps a
# visible "unmapped:..." name so contract validation flags it as unknown
# instead of silently bucketing it.
_SOURCE_MEDIUM_TO_CHANNEL: dict[tuple[str, str], str] = {
    ("google", "cpc"): "google_search",
    ("google", "organic"): "organic_search",
    ("(direct)", "(none)"): "direct",
    ("facebook", "cpc"): "meta",
    ("facebook", "referral"): "meta",
    ("instagram", "cpc"): "meta",
    ("instagram", "referral"): "meta",
    ("tiktok", "cpc"): "tiktok",
    ("newsletter", "email"): "email",
    ("mailchimp", "email"): "email",
}


def map_channel(source: Optional[str], medium: Optional[str]) -> str:
    s = (source or "").strip().lower()
    m = (medium or "").strip().lower()
    if (s, m) in _SOURCE_MEDIUM_TO_CHANNEL:
        return _SOURCE_MEDIUM_TO_CHANNEL[(s, m)]
    if m == "referral":
        return "referral"
    if m == "email":
        return "email"
    if m == "organic":
        return "organic_search"
    return f"unmapped:{s or '(unknown)'}/{m or '(unknown)'}"


def map_state(region: Optional[str]) -> str:
    r = (region or "").strip()
    if r in STATE_NAME_TO_CODE:
        return STATE_NAME_TO_CODE[r]
    if len(r) == 2 and r.isalpha():
        return r.upper()
    # Keep the raw value visible; validation flags it as unknown state.
    return r or "(not set)"


def build_query(dataset: str) -> str:
    """Daily purchase revenue by source/medium x region.

    Schema (GA4 BigQuery export): event_date 'YYYYMMDD', event_name,
    traffic_source.source / .medium, geo.region,
    ecommerce.purchase_revenue.
    """
    return f"""
SELECT
  event_date,
  traffic_source.source AS source,
  traffic_source.medium AS medium,
  geo.region AS region,
  SUM(ecommerce.purchase_revenue) AS revenue_usd,
  COUNT(*) AS purchase_events
FROM `{dataset}.events_*`
WHERE event_name = 'purchase'
GROUP BY event_date, source, medium, region
ORDER BY event_date
""".strip()


def _parse_event_date(raw: object) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    s = str(raw).strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ConnectorDataError(f"Unparseable event_date: {raw!r}")


def transform_daily_rows(
    daily_rows: Iterable[Mapping[str, object]],
    stats: Optional[dict] = None,
) -> list[ContractRow]:
    """Convert daily GA4 aggregates into weekly contract rows.

    Raises ConnectorDataError on rows that cannot be converted safely
    (bad dates, negative/non-numeric revenue) rather than dropping them
    silently. Null-revenue daily rows occur in the real GA4 public data
    (purchase events with no recorded value): those rows are skipped and
    counted in ``stats["skipped_null_revenue_rows"]`` when a stats dict is
    supplied, never converted to a fake zero. If every row is null, that
    is an error.
    """
    weekly: dict[tuple[date, str, str], float] = defaultdict(float)
    count = 0
    skipped_null = 0
    for i, raw in enumerate(daily_rows):
        count += 1
        try:
            day = _parse_event_date(raw.get("event_date"))
        except ConnectorDataError as e:
            raise ConnectorDataError(f"daily row {i}: {e}") from e
        revenue = raw.get("revenue_usd")
        if revenue is None:
            skipped_null += 1
            continue
        try:
            revenue_f = float(revenue)  # type: ignore[arg-type]
        except (TypeError, ValueError) as e:
            raise ConnectorDataError(
                f"daily row {i}: revenue_usd not numeric: {revenue!r}"
            ) from e
        if revenue_f < 0:
            raise ConnectorDataError(f"daily row {i}: negative revenue {revenue_f}")
        channel = map_channel(
            str(raw.get("source")) if raw.get("source") is not None else None,
            str(raw.get("medium")) if raw.get("medium") is not None else None,
        )
        state = map_state(
            str(raw.get("region")) if raw.get("region") is not None else None
        )
        weekly[(monday_of(day), channel, state)] += revenue_f

    if stats is not None:
        stats["daily_rows_received"] = count
        stats["skipped_null_revenue_rows"] = skipped_null
    if count == 0:
        raise ConnectorDataError("GA4 query returned zero daily rows — empty result.")
    if skipped_null == count:
        raise ConnectorDataError(
            "GA4 query returned only null-revenue daily rows — no usable data."
        )

    return [
        ContractRow(
            week_start=week,
            channel=channel,
            state=state,
            spend_usd=None,  # this source has no spend; never fake a zero
            sales=round(revenue, 2),
            outcome_metric="revenue_usd",
            source=SOURCE_NAME,
            is_sample=False,
        )
        for (week, channel, state), revenue in sorted(weekly.items())
    ]


class GoogleBigQueryRunner:
    """Production runner. Requires a GCP project (free tier is enough)."""

    def __init__(self, project: Optional[str]):
        if not project:
            raise ConnectorNotConfigured(
                "GA4 BigQuery connector is not configured: no Google Cloud "
                "project set. Create a free-tier GCP project, enable the "
                "BigQuery API, authenticate (gcloud auth application-default "
                "login or a service-account key via GOOGLE_APPLICATION_CREDENTIALS), "
                "and set GOOGLE_CLOUD_PROJECT. No live data has been pulled."
            )
        self.project = project

    def query(self, sql: str) -> list[Mapping[str, object]]:
        from google.cloud import bigquery  # lazy: only needed for live pulls

        client = bigquery.Client(project=self.project)
        job = client.query(sql)
        return [dict(row.items()) for row in job.result()]


def fetch_contract_rows(
    runner: BigQueryRunner,
    dataset: str,
    stats: Optional[dict] = None,
) -> list[ContractRow]:
    """Run the GA4 query through `runner` and convert to contract rows."""
    daily = runner.query(build_query(dataset))
    return transform_daily_rows(daily, stats=stats)
