"""The data contract: the one clean table everything in this product speaks.

Every source — the sample-company trial workspace, the GA4 BigQuery feed, and
(later) a client's Meta / Google / TikTok ad accounts plus their sales system —
must convert its data into rows of this shape before anything else touches it:

    week_start  (date, Monday)  x  channel  x  state
        -> spend_usd   (float >= 0, or None when the source has no spend,
                        e.g. the GA4 revenue feed — never silently zero)
        -> sales       (float >= 0, or None when the source is spend-only,
                        e.g. Meta/Google ad accounts — we take their spend
                        bill and deliberately ignore their claimed sales;
                        signups, orders, or revenue, named by
                        `outcome_metric` so units are never ambiguous)
        -> source      (where the row came from)
        -> is_sample   (True for trial/sample data — labelled everywhere)

Validation is explicit and loud: negative spend, missing weeks, unknown
channel names, unknown states, duplicates, nulls and bad dates are reported,
never silently dropped or coerced into wrong numbers.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

from pydantic import BaseModel, field_validator

# Canonical channel registry. A source that produces a channel outside this
# set is flagged as unknown (it may be a new channel that needs a human
# decision — the cold-start rule — or a naming mess to clean up).
KNOWN_CHANNELS: frozenset[str] = frozenset(
    {
        "meta",
        "google_search",
        "tiktok",
        "podcast",
        "tv",
        "email",
        "organic_search",
        "direct",
        "referral",
        "affiliate",
        "other",
    }
)

US_STATE_CODES: frozenset[str] = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO "
    "MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split()
)

# GA4 reports geo.region as a full name ("California"); the contract stores codes.
STATE_NAME_TO_CODE: dict[str, str] = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR",
    "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID",
    "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN",
    "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE",
    "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
    "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR",
    "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
    "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT",
    "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
    "District of Columbia": "DC",
}


class ContractRow(BaseModel):
    """One week x channel x state observation."""

    week_start: date
    channel: str
    state: str
    spend_usd: Optional[float] = None  # None = source has no spend. Not zero.
    sales: Optional[float] = None  # None = spend-only source. Not zero.
    outcome_metric: str = "signups"  # "signups" | "orders" | "revenue_usd" | "spend_only"
    source: str
    is_sample: bool = False

    @field_validator("channel", "state", "source", "outcome_metric")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if v is None or str(v).strip() == "":
            raise ValueError("must not be empty")
        return str(v).strip()


@dataclass
class ValidationIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str


@dataclass
class ValidationReport:
    row_count: int
    errors: list[ValidationIssue] = field(default_factory=list)
    warnings: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "row_count": self.row_count,
            "is_valid": self.is_valid,
            "errors": [vars(i) for i in self.errors],
            "warnings": [vars(i) for i in self.warnings],
        }


def monday_of(d: date) -> date:
    """Monday of the week containing `d` (contract weeks start Monday)."""
    return d - timedelta(days=d.weekday())


def validate_rows(
    rows: Iterable[ContractRow],
    known_channels: Optional[frozenset[str]] = None,
    known_states: Optional[frozenset[str]] = None,
    known_state_prefixes: tuple[str, ...] = (),
) -> ValidationReport:
    """Validate contract rows. Loud, specific, and never silently fixing data.

    Retail company workspaces (Phase 2) pass their own channel/geo
    registries: product families / departments / store types are the
    "channels", and Ecuadorian provinces (EC-*) or DE-NATIONAL are the
    geos. Defaults remain the ad-channel / US-state registries, so an
    unregistered channel or geo still warns loudly.
    """
    channels_registry = KNOWN_CHANNELS if known_channels is None else known_channels
    states_registry = US_STATE_CODES if known_states is None else known_states
    rows = list(rows)
    report = ValidationReport(row_count=len(rows))

    if not rows:
        report.errors.append(
            ValidationIssue("error", "empty", "No rows supplied — empty result set.")
        )
        return report

    seen_keys: set[tuple[date, str, str, str]] = set()
    series_weeks: dict[tuple[str, str], set[date]] = defaultdict(set)
    unknown_channels: set[str] = set()
    unknown_states: set[str] = set()

    for i, r in enumerate(rows):
        where = f"row {i} ({r.week_start} {r.channel} {r.state})"
        if r.spend_usd is not None and r.spend_usd < 0:
            report.errors.append(
                ValidationIssue("error", "negative_spend", f"{where}: spend_usd={r.spend_usd} < 0")
            )
        if r.sales is not None and r.sales < 0:
            report.errors.append(
                ValidationIssue("error", "negative_sales", f"{where}: sales={r.sales} < 0")
            )
        if r.spend_usd is None and r.sales is None:
            report.errors.append(
                ValidationIssue(
                    "error",
                    "no_measures",
                    f"{where}: both spend_usd and sales are null — row carries no data",
                )
            )
        if r.week_start.weekday() != 0:
            report.errors.append(
                ValidationIssue(
                    "error", "week_not_monday", f"{where}: week_start is not a Monday"
                )
            )
        key = (r.week_start, r.channel, r.state, r.source)
        if key in seen_keys:
            report.errors.append(
                ValidationIssue("error", "duplicate", f"{where}: duplicate week/channel/state/source")
            )
        seen_keys.add(key)
        series_weeks[(r.channel, r.state)].add(r.week_start)
        if r.channel not in channels_registry:
            unknown_channels.add(r.channel)
        if r.state not in states_registry and not any(
            r.state.startswith(prefix) for prefix in known_state_prefixes
        ):
            unknown_states.add(r.state)

    for ch in sorted(unknown_channels):
        report.warnings.append(
            ValidationIssue(
                "warning",
                "unknown_channel",
                f"Channel '{ch}' is not in the known registry — new channel "
                "(cold-start: human decision required) or naming mess to map.",
            )
        )
    for st in sorted(unknown_states):
        report.warnings.append(
            ValidationIssue(
                "warning", "unknown_state", f"State '{st}' is not a US state code."
            )
        )

    # Missing weeks inside a channel x state series are flagged, never silent.
    for (channel, state), weeks in sorted(series_weeks.items()):
        if len(weeks) < 2:
            continue
        expected = set()
        cur = min(weeks)
        while cur <= max(weeks):
            expected.add(cur)
            cur += timedelta(weeks=1)
        missing = sorted(expected - weeks)
        if missing:
            report.warnings.append(
                ValidationIssue(
                    "warning",
                    "missing_weeks",
                    f"{channel}/{state}: {len(missing)} missing week(s) in range, "
                    f"first missing {missing[0].isoformat()}.",
                )
            )

    # Mixed sample + real rows in one batch is a labelling hazard.
    if any(r.is_sample for r in rows) and any(not r.is_sample for r in rows):
        report.warnings.append(
            ValidationIssue(
                "warning",
                "mixed_sample_and_real",
                "Batch mixes sample and real rows — keep workspaces separate.",
            )
        )

    return report


def data_quality_report(
    rows: Iterable[ContractRow],
    known_channels: Optional[frozenset[str]] = None,
    known_states: Optional[frozenset[str]] = None,
    known_state_prefixes: tuple[str, ...] = (),
) -> dict:
    """Summary a human can read: coverage, gaps, spend availability."""
    rows = list(rows)
    validation = validate_rows(
        rows,
        known_channels=known_channels,
        known_states=known_states,
        known_state_prefixes=known_state_prefixes,
    )
    if not rows:
        return {"row_count": 0, "validation": validation.to_dict()}
    weeks = sorted({r.week_start for r in rows})
    channels = sorted({r.channel for r in rows})
    states = sorted({r.state for r in rows})
    spend_rows = sum(1 for r in rows if r.spend_usd is not None)
    sales_rows = sum(1 for r in rows if r.sales is not None)
    return {
        "row_count": len(rows),
        "week_range": [weeks[0].isoformat(), weeks[-1].isoformat()],
        "week_count": len(weeks),
        "channels": channels,
        "states": states,
        "state_count": len(states),
        "rows_with_spend": spend_rows,
        "rows_without_spend": len(rows) - spend_rows,
        "rows_with_sales": sales_rows,
        "rows_without_sales": len(rows) - sales_rows,
        "is_sample": all(r.is_sample for r in rows),
        "sources": sorted({r.source for r in rows}),
        "outcome_metrics": sorted({r.outcome_metric for r in rows}),
        "validation": validation.to_dict(),
    }
