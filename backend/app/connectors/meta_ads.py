"""Meta Marketing API connector — ad spend by state (Day 2 skeleton).

Production shape (Meta Graph API, Marketing API insights edge):

    GET https://graph.facebook.com/v21.0/act_{ad_account_id}/insights
        ?fields=spend,impressions,clicks
        &breakdowns=region
        &time_increment=1
        &time_range={"since":"2026-11-02","until":"2026-11-29"}
        &level=account
        &access_token=...

Response shape (all numeric fields are strings in the real API):

    {"data": [{"spend": "123.45", "impressions": "10000", "clicks": "250",
               "date_start": "2026-11-02", "date_stop": "2026-11-02",
               "region": "California"}],
     "paging": {"cursors": {...}, "next": "https://graph.facebook.com/..."}}

We take ONLY spend — the bill, a hard fact. Meta's claimed conversions are
deliberately never requested: the platform is player and referee, so its
sales claims are an opinion the model must not ingest. Rows therefore carry
sales=None, outcome_metric="spend_only" (never a fake zero).

Honest status: no Meta credentials exist yet. A live pull needs a Meta
developer app, ads_read permission via App Review, business verification,
and a client/test ad account — all Tarash's actions later. Until
META_ACCESS_TOKEN + META_AD_ACCOUNT_ID are set, the client raises
ConnectorNotConfigured and status reporting says "pending app + test ad
account". No data is faked. Transformation logic is fully tested against
recorded-schema fixtures matching the response shape above.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date
from typing import Callable, Iterable, Mapping, Optional

from ..contract import STATE_NAME_TO_CODE, ContractRow, monday_of
from .errors import ConnectorDataError, ConnectorNotConfigured

SOURCE_NAME = "meta_marketing_api"
CHANNEL = "meta"
GRAPH_API_VERSION = "v21.0"
GRAPH_BASE = "https://graph.facebook.com"

# Transport: url -> parsed JSON dict. Injectable so tests use fixtures and
# production uses urllib (no extra dependency).
Transport = Callable[[str], Mapping[str, object]]


def build_insights_url(
    ad_account_id: str,
    access_token: str,
    since: date,
    until: date,
) -> str:
    """Insights URL for daily spend broken down by region (US state)."""
    account = ad_account_id if ad_account_id.startswith("act_") else f"act_{ad_account_id}"
    params = {
        "fields": "spend,impressions,clicks",
        "breakdowns": "region",
        "time_increment": "1",
        "time_range": json.dumps(
            {"since": since.isoformat(), "until": until.isoformat()}
        ),
        "level": "account",
        "limit": "500",
        "access_token": access_token,
    }
    return (
        f"{GRAPH_BASE}/{GRAPH_API_VERSION}/{account}/insights?"
        + urllib.parse.urlencode(params)
    )


def _map_region(region: Optional[str]) -> str:
    r = (region or "").strip()
    if r in STATE_NAME_TO_CODE:
        return STATE_NAME_TO_CODE[r]
    if len(r) == 2 and r.isalpha():
        return r.upper()
    # Unknown/non-US region: keep raw value visible; validation flags it.
    return r or "(not set)"


def transform_insights_rows(
    daily_rows: Iterable[Mapping[str, object]],
    stats: Optional[dict] = None,
) -> list[ContractRow]:
    """Convert daily Meta insights rows into weekly contract rows.

    Consistent with the GA4 connector's null handling: null-spend rows are
    skipped and counted in stats (never faked as zero); negative,
    non-numeric spend or bad dates raise ConnectorDataError. If every row
    is null-spend, that is an error.
    """
    weekly: dict[tuple[date, str], float] = defaultdict(float)
    count = 0
    skipped_null = 0
    for i, raw in enumerate(daily_rows):
        count += 1
        raw_date = raw.get("date_start")
        try:
            day = date.fromisoformat(str(raw_date).strip())
        except (TypeError, ValueError) as e:
            raise ConnectorDataError(
                f"insights row {i}: unparseable date_start {raw_date!r}"
            ) from e
        spend = raw.get("spend")
        if spend is None:
            skipped_null += 1
            continue
        try:
            spend_f = float(spend)  # type: ignore[arg-type]
        except (TypeError, ValueError) as e:
            raise ConnectorDataError(
                f"insights row {i}: spend not numeric: {spend!r}"
            ) from e
        if spend_f < 0:
            raise ConnectorDataError(f"insights row {i}: negative spend {spend_f}")
        region = raw.get("region")
        state = _map_region(str(region) if region is not None else None)
        weekly[(monday_of(day), state)] += spend_f

    if stats is not None:
        stats["daily_rows_received"] = count
        stats["skipped_null_spend_rows"] = skipped_null
    if count == 0:
        raise ConnectorDataError("Meta insights returned zero rows — empty result.")
    if skipped_null == count:
        raise ConnectorDataError(
            "Meta insights returned only null-spend rows — no usable data."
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


def _urllib_transport(url: str) -> Mapping[str, object]:
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (fixed host)
        return json.loads(resp.read().decode("utf-8"))


class MetaAdsClient:
    """Production client. Requires app-review-approved credentials."""

    def __init__(
        self,
        access_token: Optional[str],
        ad_account_id: Optional[str],
        transport: Optional[Transport] = None,
    ):
        if not access_token or not ad_account_id:
            raise ConnectorNotConfigured(
                "Meta Marketing API connector is not configured: no access "
                "token / ad account set. A live pull needs a Meta developer "
                "app, ads_read permission via App Review, business "
                "verification, and a client or test ad account; then set "
                "META_ACCESS_TOKEN and META_AD_ACCOUNT_ID. No live data has "
                "been pulled and none is claimed."
            )
        self.access_token = access_token
        self.ad_account_id = ad_account_id
        self.transport = transport or _urllib_transport

    def fetch_daily_rows(self, since: date, until: date) -> list[Mapping[str, object]]:
        """All daily insight rows, following paging.next until exhausted."""
        url: Optional[str] = build_insights_url(
            self.ad_account_id, self.access_token, since, until
        )
        rows: list[Mapping[str, object]] = []
        while url:
            payload = self.transport(url)
            if "error" in payload:
                err = payload["error"]
                message = err.get("message") if isinstance(err, Mapping) else str(err)
                raise ConnectorDataError(f"Meta Graph API error: {message}")
            data = payload.get("data")
            if not isinstance(data, list):
                raise ConnectorDataError(
                    "Meta Graph API response has no 'data' list — unexpected shape."
                )
            rows.extend(data)
            paging = payload.get("paging")
            url = paging.get("next") if isinstance(paging, Mapping) else None
        return rows

    def fetch_contract_rows(
        self,
        since: date,
        until: date,
        stats: Optional[dict] = None,
    ) -> list[ContractRow]:
        return transform_insights_rows(self.fetch_daily_rows(since, until), stats=stats)
