"""Google Ads API connector — ad spend (cost) by geo (Day 2 skeleton).

Production shape (Google Ads API, GAQL via googleAds:searchStream):

    POST https://googleads.googleapis.com/v18/customers/{customer_id}/googleAds:searchStream
    Headers: Authorization: Bearer <oauth access token>
             developer-token: <developer token>
             login-customer-id: <manager account id, if applicable>
    Body: {"query": "<GAQL>"}

GAQL for daily cost by state (geographic_view):

    SELECT segments.date, segments.geo_target_state,
           metrics.cost_micros, metrics.impressions, metrics.clicks
    FROM geographic_view
    WHERE segments.date BETWEEN '2026-11-02' AND '2026-11-29'

searchStream returns a JSON array of batches, each {"results": [...]}.
Each result row (REST camelCase shape):

    {"segments": {"date": "2026-11-02",
                  "geoTargetState": "geoTargetConstants/21137"},
     "metrics": {"costMicros": "123450000", "impressions": "10000",
                 "clicks": "250"}}

Note the geo segment is a resource name, not a state name: production code
must resolve it via the geo_target_constant resource (build_geo_resolve_gaql
below) into a canonical name like "California,United States" before mapping
to a contract state code. The transform therefore takes a
{resource_name: canonical_name} mapping; unmapped resources stay visible
for validation to flag, never guessed.

We take ONLY cost — the bill. Google's claimed conversions are deliberately
never selected. cost_micros / 1,000,000 = spend_usd. Rows carry sales=None,
outcome_metric="spend_only".

Honest status: no Google Ads credentials exist yet. A live pull needs a
developer token (Basic/Standard access approval), an OAuth client + refresh
token, and a client/test customer account — Tarash's actions later. Until
GOOGLE_ADS_DEVELOPER_TOKEN + GOOGLE_ADS_CUSTOMER_ID (+ OAuth) are set, the
client raises ConnectorNotConfigured and status reporting says "pending
developer token". Test accounts hold no serving data, so even then real
spend requires a real client account. Transformation logic is fully tested
against recorded-schema fixtures.
"""

from __future__ import annotations

import json
import urllib.request
from collections import defaultdict
from datetime import date
from typing import Callable, Iterable, Mapping, Optional

from ..contract import STATE_NAME_TO_CODE, ContractRow, monday_of
from .errors import ConnectorDataError, ConnectorNotConfigured

SOURCE_NAME = "google_ads_api"
CHANNEL = "google_search"
API_VERSION = "v18"
API_BASE = "https://googleads.googleapis.com"

# Transport: (url, headers, json_body) -> parsed JSON (list of batches).
Transport = Callable[[str, Mapping[str, str], Mapping[str, object]], object]


def build_gaql(since: date, until: date) -> str:
    """Daily cost by state. Spend only — conversions deliberately absent."""
    return (
        "SELECT segments.date, segments.geo_target_state, "
        "metrics.cost_micros, metrics.impressions, metrics.clicks "
        "FROM geographic_view "
        f"WHERE segments.date BETWEEN '{since.isoformat()}' AND '{until.isoformat()}' "
        "ORDER BY segments.date"
    )


def build_geo_resolve_gaql(resource_names: Iterable[str]) -> str:
    """Resolve geoTargetConstants resource names to canonical names."""
    names = ", ".join(f"'{n}'" for n in sorted(set(resource_names)))
    return (
        "SELECT geo_target_constant.resource_name, geo_target_constant.name, "
        "geo_target_constant.canonical_name, geo_target_constant.country_code, "
        "geo_target_constant.target_type "
        f"FROM geo_target_constant WHERE geo_target_constant.resource_name IN ({names})"
    )


def _map_geo(resource_name: Optional[str], geo_names: Mapping[str, str]) -> str:
    if not resource_name:
        return "(not set)"
    canonical = geo_names.get(resource_name)
    if canonical is None:
        # Unresolved resource: keep visible; validation flags unknown state.
        return resource_name
    # Canonical names look like "California,United States".
    name = canonical.split(",")[0].strip()
    if name in STATE_NAME_TO_CODE:
        return STATE_NAME_TO_CODE[name]
    if len(name) == 2 and name.isalpha():
        return name.upper()
    return name or "(not set)"


def transform_result_rows(
    result_rows: Iterable[Mapping[str, object]],
    geo_names: Optional[Mapping[str, str]] = None,
    stats: Optional[dict] = None,
) -> list[ContractRow]:
    """Convert daily Google Ads result rows into weekly contract rows.

    Consistent with GA4/Meta null handling: rows with null cost_micros are
    skipped and counted in stats (never faked as zero); negative,
    non-numeric cost or bad dates raise ConnectorDataError. If every row
    is null-cost, that is an error.
    """
    geo_names = geo_names or {}
    weekly: dict[tuple[date, str], float] = defaultdict(float)
    count = 0
    skipped_null = 0
    for i, raw in enumerate(result_rows):
        count += 1
        segments = raw.get("segments")
        metrics = raw.get("metrics")
        if not isinstance(segments, Mapping) or not isinstance(metrics, Mapping):
            raise ConnectorDataError(
                f"result row {i}: missing segments/metrics — unexpected shape"
            )
        raw_date = segments.get("date")
        try:
            day = date.fromisoformat(str(raw_date).strip())
        except (TypeError, ValueError) as e:
            raise ConnectorDataError(
                f"result row {i}: unparseable segments.date {raw_date!r}"
            ) from e
        cost_micros = metrics.get("costMicros")
        if cost_micros is None:
            skipped_null += 1
            continue
        try:
            micros = int(str(cost_micros).strip())
        except (TypeError, ValueError) as e:
            raise ConnectorDataError(
                f"result row {i}: costMicros not an integer: {cost_micros!r}"
            ) from e
        if micros < 0:
            raise ConnectorDataError(f"result row {i}: negative costMicros {micros}")
        geo = segments.get("geoTargetState")
        state = _map_geo(str(geo) if geo is not None else None, geo_names)
        weekly[(monday_of(day), state)] += micros / 1_000_000

    if stats is not None:
        stats["daily_rows_received"] = count
        stats["skipped_null_cost_rows"] = skipped_null
    if count == 0:
        raise ConnectorDataError("Google Ads query returned zero rows — empty result.")
    if skipped_null == count:
        raise ConnectorDataError(
            "Google Ads query returned only null-cost rows — no usable data."
        )

    return [
        ContractRow(
            week_start=week,
            channel=CHANNEL,
            state=state,
            spend_usd=round(spend, 2),
            sales=None,  # spend-only source; claimed conversions never ingested
            outcome_metric="spend_only",
            source=SOURCE_NAME,
            is_sample=False,
        )
        for (week, state), spend in sorted(weekly.items())
    ]


def _urllib_transport(
    url: str, headers: Mapping[str, str], body: Mapping[str, object]
) -> object:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 (fixed host)
        return json.loads(resp.read().decode("utf-8"))


class GoogleAdsClient:
    """Production client. Requires developer token + OAuth + customer id."""

    def __init__(
        self,
        developer_token: Optional[str],
        customer_id: Optional[str],
        access_token: Optional[str] = None,
        login_customer_id: Optional[str] = None,
        transport: Optional[Transport] = None,
    ):
        if not developer_token or not customer_id:
            raise ConnectorNotConfigured(
                "Google Ads API connector is not configured: no developer "
                "token / customer id set. A live pull needs a Google Ads "
                "developer token (access-level approval), an OAuth client + "
                "refresh token, and a client or test customer account; then "
                "set GOOGLE_ADS_DEVELOPER_TOKEN and GOOGLE_ADS_CUSTOMER_ID. "
                "Note test accounts hold no serving data. No live data has "
                "been pulled and none is claimed."
            )
        self.developer_token = developer_token
        self.customer_id = customer_id.replace("-", "")
        self.access_token = access_token
        self.login_customer_id = (
            login_customer_id.replace("-", "") if login_customer_id else None
        )
        self.transport = transport or _urllib_transport

    def _search_stream(self, query: str) -> list[Mapping[str, object]]:
        url = (
            f"{API_BASE}/{API_VERSION}/customers/{self.customer_id}"
            "/googleAds:searchStream"
        )
        headers = {"developer-token": self.developer_token}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if self.login_customer_id:
            headers["login-customer-id"] = self.login_customer_id
        payload = self.transport(url, headers, {"query": query})
        if isinstance(payload, Mapping) and "error" in payload:
            err = payload["error"]
            message = err.get("message") if isinstance(err, Mapping) else str(err)
            raise ConnectorDataError(f"Google Ads API error: {message}")
        if not isinstance(payload, list):
            raise ConnectorDataError(
                "Google Ads searchStream response is not a batch list — "
                "unexpected shape."
            )
        rows: list[Mapping[str, object]] = []
        for batch in payload:
            if isinstance(batch, Mapping):
                results = batch.get("results") or []
                rows.extend(results)
        return rows

    def fetch_contract_rows(
        self,
        since: date,
        until: date,
        stats: Optional[dict] = None,
    ) -> list[ContractRow]:
        daily = self._search_stream(build_gaql(since, until))
        # Resolve geo resource names to canonical names before mapping.
        resources = {
            str(r["segments"]["geoTargetState"])  # type: ignore[index]
            for r in daily
            if isinstance(r.get("segments"), Mapping)
            and r["segments"].get("geoTargetState")  # type: ignore[union-attr]
        }
        geo_names: dict[str, str] = {}
        if resources:
            for r in self._search_stream(build_geo_resolve_gaql(resources)):
                const = r.get("geoTargetConstant")
                if isinstance(const, Mapping) and const.get("resourceName"):
                    geo_names[str(const["resourceName"])] = str(
                        const.get("canonicalName") or const.get("name") or ""
                    )
        return transform_result_rows(daily, geo_names=geo_names, stats=stats)
