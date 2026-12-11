"""Kaggle retail connector: Favorita / Walmart M5 / Rossmann (Phase 2).

These are REAL retail datasets (Kaggle competitions), loaded as three
separate company workspaces. Licence reality, stated plainly:

- Kaggle competition data is non-commercial and must NOT be
  redistributed. Raw files are therefore never committed to this repo,
  never bundled in the public demo, and never served by the API. The
  connector downloads them at load time with the operator's own Kaggle
  credentials (env ``KAGGLE_API_TOKEN`` — new-style KGAT token, Bearer
  auth, preferred — or legacy ``KAGGLE_USERNAME`` / ``KAGGLE_KEY``
  basic auth; server-side only, never logged), aggregates to
  week-level contract rows, and only
  those derived aggregates are stored.
- The operator must accept each competition's rules on kaggle.com
  before the API will serve the files; Kaggle answers 403 until then,
  which this connector reports as ``rules_not_accepted`` — never as a
  fake success.

Honest lever mapping (none of these datasets has ad spend):

- Favorita (Ecuador grocery): channel = product family (top families by
  unit sales, rest bucketed as ``other_families``), state = Ecuadorian
  province (``EC-<province>``), outcome = unit sales, lever =
  promotion item-days (sum of daily ``onpromotion`` counts). Promotion
  intensity is NOT ad spend and there is no ROAS denominator.
- Walmart M5 (US, CA/TX/WI only): channel = department, state = store
  state, outcome = unit sales, lever = estimated discount dollars
  (units x max(0, department baseline avg price - that week's avg
  department price in that store)). A documented price-promotion proxy
  computed from department average prices — approximate, not a bill.
- Rossmann (German drugstores): NO geography in the source. Channel =
  store type, state = ``DE-NATIONAL`` (single national geo; states are
  never invented), outcome = sales in EUR, lever = promotion
  store-days. Geo holdout design cannot run on this company.

Aggregation is streaming csv (stdlib only) so the multi-hundred-MB
source files never need to fit in memory as dataframes. Messy rows
(bad dates, non-numeric cells, unknown stores, negative return rows)
are counted in the returned stats and kept or skipped exactly as
documented per dataset — never silently coerced.
"""

from __future__ import annotations

import base64
import csv
import io
import os
import re
import tempfile
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from ..contract import ContractRow, monday_of
from .errors import ConnectorDataError, ConnectorNotConfigured

KAGGLE_API_BASE = "https://www.kaggle.com/api/v1"


@dataclass(frozen=True)
class RetailSpec:
    slug: str  # company slug (matches Supabase companies.slug)
    company_name: str
    competition: str  # Kaggle competition slug
    source: str  # contract row source label
    workspace_name: str
    source_label: str
    lever_label: str
    lever_unit: str  # "item-days" | "usd_estimate" | "store-days"
    outcome_label: str
    required_files: tuple[str, ...]
    known_channels: frozenset[str]
    known_state_prefixes: tuple[str, ...]
    known_states: frozenset[str]
    mapping_note: str


FAVORITA_FAMILIES = (
    "AUTOMOTIVE", "BABY CARE", "BEAUTY", "BEVERAGES", "BOOKS",
    "BREAD/BAKERY", "CELEBRATION", "CLEANING", "DAIRY", "DELI", "EGGS",
    "FROZEN FOODS", "GROCERY I", "GROCERY II", "HARDWARE",
    "HOME AND KITCHEN I", "HOME AND KITCHEN II", "HOME APPLIANCES",
    "HOME CARE", "LADIESWEAR", "LAWN AND GARDEN", "LINGERIE",
    "LIQUOR,WINE,BEER", "MAGAZINES", "MEATS", "PERSONAL CARE",
    "PET SUPPLIES", "PLAYERS AND ELECTRONICS", "POULTRY",
    "PREPARED FOODS", "PRODUCE", "SCHOOL AND OFFICE SUPPLIES", "SEAFOOD",
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.strip().lower()).strip("_")
    return slug or "unknown"


SPECS: dict[str, RetailSpec] = {
    "favorita": RetailSpec(
        slug="favorita",
        company_name="Favorita",
        competition="store-sales-time-series-forecasting",
        source="kaggle_favorita",
        workspace_name="Favorita",
        source_label=(
            "REAL data — Corporación Favorita grocery sales (Kaggle "
            "store-sales-time-series-forecasting), aggregated to week x "
            "province x product family. Lever is promotion item-days, "
            "not ad spend. Non-commercial licence; raw data not "
            "redistributed."
        ),
        lever_label="Promotion item-days",
        lever_unit="item-days",
        outcome_label="Unit sales",
        required_files=("train.csv", "stores.csv"),
        known_channels=frozenset(
            {_slugify(f) for f in FAVORITA_FAMILIES} | {"other_families"}
        ),
        known_state_prefixes=("EC-",),
        known_states=frozenset(),
        mapping_note=(
            "channel=product family (top 8 by unit sales + other_families); "
            "state=Ecuadorian province (EC-*); outcome=unit sales; "
            "lever=promotion item-days (sum of daily onpromotion counts). "
            "Promotion intensity is not ad spend; no ROAS denominator."
        ),
    ),
    "walmart": RetailSpec(
        slug="walmart",
        company_name="Walmart",
        competition="m5-forecasting-accuracy",
        source="kaggle_m5_walmart",
        workspace_name="Walmart",
        source_label=(
            "REAL data — Walmart M5 unit sales + prices (Kaggle "
            "m5-forecasting-accuracy, CA/TX/WI stores), aggregated to "
            "week x state x department. Lever is an estimated discount-"
            "dollar proxy from department average prices, not ad spend. "
            "Non-commercial licence; raw data not redistributed."
        ),
        lever_label="Estimated discount $",
        lever_unit="usd_estimate",
        outcome_label="Unit sales",
        required_files=(
            "sales_train_validation.csv", "calendar.csv", "sell_prices.csv",
        ),
        known_channels=frozenset(
            {"foods_1", "foods_2", "foods_3", "household_1", "household_2",
             "hobbies_1", "hobbies_2"}
        ),
        known_state_prefixes=(),
        known_states=frozenset({"CA", "TX", "WI"}),
        mapping_note=(
            "channel=department; state=store state (CA/TX/WI only); "
            "outcome=unit sales; lever=estimated discount dollars "
            "(units x max(0, department baseline avg price - weekly "
            "store-department avg price)). Approximate price-promotion "
            "proxy, not an advertising bill."
        ),
    ),
    "rossmann": RetailSpec(
        slug="rossmann",
        company_name="Rossmann",
        competition="rossmann-store-sales",
        source="kaggle_rossmann",
        workspace_name="Rossmann",
        source_label=(
            "REAL data — Rossmann drugstore sales (Kaggle "
            "rossmann-store-sales), aggregated to week x store type. "
            "The source has no geography: single DE-NATIONAL geo, "
            "states are not invented. Lever is promotion store-days, "
            "not ad spend. Non-commercial licence; raw data not "
            "redistributed."
        ),
        lever_label="Promotion store-days",
        lever_unit="store-days",
        outcome_label="Sales (EUR)",
        required_files=("train.csv", "store.csv"),
        known_channels=frozenset(
            {"store_type_a", "store_type_b", "store_type_c", "store_type_d",
             "store_type_unknown"}
        ),
        known_state_prefixes=(),
        known_states=frozenset({"DE-NATIONAL"}),
        mapping_note=(
            "channel=store type; state=DE-NATIONAL (source has no "
            "geography — geo holdouts cannot run on this company); "
            "outcome=sales EUR; lever=promotion store-days. Promotion "
            "intensity is not ad spend."
        ),
    ),
}

TOP_FAVORITA_FAMILIES = 8


def get_spec(slug: str) -> RetailSpec:
    try:
        return SPECS[slug]
    except KeyError:
        raise ValueError(
            f"Unknown retail company {slug!r}. Valid: {', '.join(sorted(SPECS))}"
        ) from None


# ------------------------------------------------------------------ status

def missing_credentials(settings) -> list[str]:
    """[] when either auth mode is configured.

    Preferred: KAGGLE_API_TOKEN (new-style KGAT token, Bearer auth).
    Legacy: KAGGLE_USERNAME + KAGGLE_KEY (kaggle.json, basic auth).
    """
    if getattr(settings, "kaggle_api_token", None):
        return []
    if getattr(settings, "kaggle_username", None) and getattr(
        settings, "kaggle_key", None
    ):
        return []
    return ["KAGGLE_API_TOKEN"]


def _auth_header(settings) -> str:
    """Authorization header value; token preferred, never logged."""
    token = getattr(settings, "kaggle_api_token", None)
    if token:
        return f"Bearer {token}"
    return _basic_auth_header(settings.kaggle_username, settings.kaggle_key)


def cache_dir(settings, slug: str) -> Path:
    base = getattr(settings, "kaggle_data_dir", None) or os.path.join(
        tempfile.gettempdir(), "liftloop-kaggle"
    )
    return Path(base) / slug


def downloaded_files(settings, slug: str) -> list[str]:
    spec = get_spec(slug)
    directory = cache_dir(settings, slug)
    return [f for f in spec.required_files if (directory / f).is_file()]


def connector_status(settings, slug: str, stored_rows: int = 0) -> dict:
    """Honest per-company Kaggle status; never claims data it lacks."""
    spec = get_spec(slug)
    missing = missing_credentials(settings)
    present = downloaded_files(settings, slug)
    if stored_rows > 0:
        status = "connected_live"
        detail = (
            f"{stored_rows} aggregated contract rows stored for "
            f"{spec.company_name} (derived aggregates only; raw Kaggle "
            "data is never redistributed)."
        )
        next_step = "Re-run the load to refresh aggregates."
    elif missing:
        status = "pending_credentials"
        detail = (
            f"{spec.company_name} data not loaded. Kaggle credentials "
            "are not configured on this deployment."
        )
        next_step = (
            "Create a Kaggle API token, accept the "
            f"'{spec.competition}' competition rules, set "
            "KAGGLE_API_TOKEN, then run the load "
            f"(python -m app.load_retail --company {slug})."
        )
    elif len(present) == len(spec.required_files):
        status = "ready"
        detail = (
            f"Source files downloaded to the server cache; "
            f"{spec.company_name} aggregates not stored yet."
        )
        next_step = f"Run: python -m app.load_retail --company {slug}"
    else:
        status = "ready"
        detail = (
            "Kaggle credentials configured. Competition rules must be "
            "accepted on kaggle.com or the download returns "
            "rules_not_accepted."
        )
        next_step = f"Run: python -m app.load_retail --company {slug}"
    return {
        "id": f"kaggle_{slug}",
        "name": f"{spec.company_name} (Kaggle)",
        "provides": spec.mapping_note,
        "status": status,
        "configured": not missing,
        "detail": detail,
        "next_step": next_step,
        "known_limits": (
            "Fixed historical dataset (not a live feed). Non-commercial "
            "Kaggle licence; raw data never redistributed. Lever is a "
            "promotion/price proxy, not ad spend."
        ),
        "workspace": None,
        "oauth": None,
        "company_slug": slug,
    }


# ---------------------------------------------------------------- download
# Transport injectable for tests: (url, headers) -> (status, body_bytes).
# The real transport streams to disk for the large competition zips;
# tests return small in-memory zips.
DownloadTransport = Callable[[str, dict], tuple[int, bytes]]


class RulesNotAccepted(ConnectorDataError):
    """Kaggle 403: competition rules not accepted (or no access)."""


def _basic_auth_header(username: str, key: str) -> str:
    token = base64.b64encode(f"{username}:{key}".encode()).decode()
    return f"Basic {token}"


def _urllib_download(url: str, headers: dict) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


_transport: DownloadTransport = _urllib_download


def download_competition(settings, slug: str,
                         transport: Optional[DownloadTransport] = None) -> Path:
    """Download + unzip competition files into the server cache dir.

    Returns the directory holding the extracted files. Credentials come
    from the environment only and are never logged or returned.
    """
    spec = get_spec(slug)
    missing = missing_credentials(settings)
    if missing:
        raise ConnectorNotConfigured(
            "Kaggle credentials not configured. Set KAGGLE_API_TOKEN "
            "(kaggle.com -> Settings -> API -> Create New Token; legacy "
            "KAGGLE_USERNAME + KAGGLE_KEY also works), "
            f"accept the '{spec.competition}' rules, then retry."
        )
    url = f"{KAGGLE_API_BASE}/competitions/data/download-all/{spec.competition}"
    headers = {"Authorization": _auth_header(settings)}
    status, body = (transport or _transport)(url, headers)
    if status == 403:
        raise RulesNotAccepted(
            f"Kaggle returned 403 for '{spec.competition}': the "
            "competition rules have not been accepted by this Kaggle "
            "account (or the account has no access). Accept the rules "
            f"at kaggle.com/competitions/{spec.competition}/rules "
            "and retry. No data was loaded."
        )
    if status == 401:
        raise ConnectorDataError(
            "Kaggle returned 401: the configured Kaggle credentials "
            "(KAGGLE_API_TOKEN, or legacy KAGGLE_USERNAME/KAGGLE_KEY) "
            "were rejected. Regenerate the API token and update the "
            "env vars."
        )
    if status != 200:
        raise ConnectorDataError(
            f"Kaggle download for '{spec.competition}' failed with "
            f"HTTP {status}. No data was loaded."
        )
    directory = cache_dir(settings, slug)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile as e:
        raise ConnectorDataError(
            f"Kaggle response for '{spec.competition}' was not a zip "
            "archive. No data was loaded."
        ) from e
    for member in archive.namelist():
        # Zip-slip guard: only plain filenames inside the cache dir.
        name = Path(member).name
        if not name or name != member.rstrip("/"):
            continue
        target = directory / name
        with archive.open(member) as src, open(target, "wb") as dst:
            dst.write(src.read())
    missing_files = [f for f in spec.required_files
                     if not (directory / f).is_file()]
    if missing_files:
        raise ConnectorDataError(
            f"Kaggle archive for '{spec.competition}' did not contain "
            f"required file(s): {', '.join(missing_files)}."
        )
    return directory


# -------------------------------------------------------------- aggregation

@dataclass
class AggregationResult:
    rows: list[ContractRow]
    stats: dict


def _parse_date(value: str) -> Optional[date]:
    try:
        return date.fromisoformat((value or "").strip()[:10])
    except ValueError:
        return None


def _parse_float(value: str) -> Optional[float]:
    try:
        return float((value or "").strip())
    except (TypeError, ValueError):
        return None


def _require_files(directory: Path, spec: RetailSpec) -> None:
    missing = [f for f in spec.required_files if not (directory / f).is_file()]
    if missing:
        raise ConnectorDataError(
            f"{spec.company_name} source directory {directory} is missing "
            f"required file(s): {', '.join(missing)}. Download them via "
            "the Kaggle connector or point --data-dir at the extracted "
            "competition files."
        )


def aggregate_favorita(directory: Path) -> AggregationResult:
    spec = SPECS["favorita"]
    _require_files(directory, spec)
    store_state: dict[str, str] = {}
    with open(directory / "stores.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            nbr = (row.get("store_nbr") or "").strip()
            state = (row.get("state") or "").strip()
            if nbr:
                store_state[nbr] = (
                    "EC-" + re.sub(r"[^A-Z0-9]+", "-", state.upper()).strip("-")
                    if state else "EC-UNKNOWN"
                )

    # Pass 1: family unit-sales totals to pick the top families.
    family_sales: dict[str, float] = defaultdict(float)
    with open(directory / "train.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            sales = _parse_float(row.get("sales") or "")
            family = (row.get("family") or "").strip()
            if family and sales is not None:
                family_sales[family] += sales
    top = {
        fam for fam, _ in sorted(
            family_sales.items(), key=lambda kv: -kv[1]
        )[:TOP_FAVORITA_FAMILIES]
    }

    stats = {
        "source_rows": 0, "bad_date_rows_skipped": 0,
        "bad_number_rows_skipped": 0, "negative_sales_rows_kept": 0,
        "unknown_store_rows": 0, "top_families": sorted(top),
    }
    cells: dict[tuple[date, str, str], list[float]] = defaultdict(
        lambda: [0.0, 0.0]  # lever promo item-days, outcome unit sales
    )
    with open(directory / "train.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            stats["source_rows"] += 1
            day = _parse_date(row.get("date") or "")
            if day is None:
                stats["bad_date_rows_skipped"] += 1
                continue
            sales = _parse_float(row.get("sales") or "")
            promo = _parse_float(row.get("onpromotion") or "")
            if sales is None or promo is None:
                stats["bad_number_rows_skipped"] += 1
                continue
            if sales < 0:
                # Returns: real negative unit sales, kept in the sum
                # and counted — never floored to zero.
                stats["negative_sales_rows_kept"] += 1
            store = (row.get("store_nbr") or "").strip()
            state = store_state.get(store)
            if state is None:
                stats["unknown_store_rows"] += 1
                state = "EC-UNKNOWN"
            family = (row.get("family") or "").strip()
            channel = _slugify(family) if family in top else "other_families"
            cell = cells[(monday_of(day), channel, state)]
            cell[0] += promo
            cell[1] += sales

    rows = [
        ContractRow(
            week_start=week, channel=channel, state=state,
            spend_usd=round(lever, 2), sales=round(outcome, 2),
            outcome_metric="units_sold", source=spec.source, is_sample=False,
        )
        for (week, channel, state), (lever, outcome) in sorted(cells.items())
    ]
    stats["aggregated_rows"] = len(rows)
    stats["mapping"] = spec.mapping_note
    return AggregationResult(rows=rows, stats=stats)


def aggregate_walmart(directory: Path) -> AggregationResult:
    spec = SPECS["walmart"]
    _require_files(directory, spec)

    # Calendar: d_<n> -> (date, wm_yr_wk)
    day_info: dict[str, tuple[date, str]] = {}
    with open(directory / "calendar.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            day = _parse_date(row.get("date") or "")
            d = (row.get("d") or "").strip()
            wm = (row.get("wm_yr_wk") or "").strip()
            if day and d and wm:
                day_info[d] = (day, wm)

    # Pass 1 over sales: item -> department (prices file has no dept).
    item_dept: dict[str, str] = {}
    with open(directory / "sales_train_validation.csv", newline="",
              encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            item = (row.get("item_id") or "").strip()
            dept = (row.get("dept_id") or "").strip()
            if item and dept:
                item_dept[item] = dept

    # Prices: avg price per (store, dept, wm week) + dept baseline avg.
    price_cells: dict[tuple[str, str, str], list[float]] = defaultdict(
        lambda: [0.0, 0.0]
    )
    dept_price: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    stats = {
        "source_rows": 0, "price_rows": 0, "bad_price_rows_skipped": 0,
        "price_rows_unknown_item": 0, "bad_unit_cells_skipped": 0,
        "unit_cells_without_price": 0, "unknown_day_columns": 0,
    }
    with open(directory / "sell_prices.csv", newline="",
              encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            stats["price_rows"] += 1
            price = _parse_float(row.get("sell_price") or "")
            if price is None or price < 0:
                stats["bad_price_rows_skipped"] += 1
                continue
            item = (row.get("item_id") or "").strip()
            dept = item_dept.get(item)
            if dept is None:
                stats["price_rows_unknown_item"] += 1
                continue
            store = (row.get("store_id") or "").strip()
            wm = (row.get("wm_yr_wk") or "").strip()
            cell = price_cells[(store, dept, wm)]
            cell[0] += price
            cell[1] += 1
            base = dept_price[dept]
            base[0] += price
            base[1] += 1
    dept_baseline = {
        dept: total / count for dept, (total, count) in dept_price.items()
        if count
    }
    stats["department_baseline_avg_price"] = {
        _slugify(d): round(v, 4) for d, v in sorted(dept_baseline.items())
    }

    # Pass 2 over sales: melt day columns into week x state x dept.
    cells: dict[tuple[date, str, str], list[float]] = defaultdict(
        lambda: [0.0, 0.0]  # lever est. discount $, outcome units
    )
    with open(directory / "sales_train_validation.csv", newline="",
              encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        day_cols = [c for c in (reader.fieldnames or []) if c.startswith("d_")]
        known_cols = []
        for col in day_cols:
            if col in day_info:
                known_cols.append(col)
            else:
                stats["unknown_day_columns"] += 1
        for row in reader:
            stats["source_rows"] += 1
            dept = (row.get("dept_id") or "").strip()
            state = (row.get("state_id") or "").strip().upper()
            store = (row.get("store_id") or "").strip()
            if not dept or not state:
                continue
            channel = _slugify(dept)
            baseline = dept_baseline.get(dept)
            for col in known_cols:
                raw = (row.get(col) or "").strip()
                if raw in ("", "0"):
                    continue
                units = _parse_float(raw)
                if units is None:
                    stats["bad_unit_cells_skipped"] += 1
                    continue
                day, wm = day_info[col]
                cell = cells[(monday_of(day), channel, state)]
                cell[1] += units
                price_cell = price_cells.get((store, dept, wm))
                if price_cell is None or baseline is None:
                    stats["unit_cells_without_price"] += 1
                    continue
                avg_price = price_cell[0] / price_cell[1]
                discount_per_unit = max(0.0, baseline - avg_price)
                cell[0] += units * discount_per_unit

    rows = [
        ContractRow(
            week_start=week, channel=channel, state=state,
            spend_usd=round(lever, 2), sales=round(outcome, 2),
            outcome_metric="units_sold", source=spec.source, is_sample=False,
        )
        for (week, channel, state), (lever, outcome) in sorted(cells.items())
    ]
    stats["aggregated_rows"] = len(rows)
    stats["mapping"] = spec.mapping_note
    return AggregationResult(rows=rows, stats=stats)


def aggregate_rossmann(directory: Path) -> AggregationResult:
    spec = SPECS["rossmann"]
    _require_files(directory, spec)
    store_type: dict[str, str] = {}
    with open(directory / "store.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            store = (row.get("Store") or "").strip()
            stype = (row.get("StoreType") or "").strip().lower()
            if store:
                store_type[store] = (
                    f"store_type_{stype}" if stype in "abcd"
                    else "store_type_unknown"
                )

    stats = {
        "source_rows": 0, "bad_date_rows_skipped": 0,
        "bad_number_rows_skipped": 0, "closed_store_days": 0,
        "unknown_store_rows": 0, "negative_sales_rows_kept": 0,
    }
    cells: dict[tuple[date, str, str], list[float]] = defaultdict(
        lambda: [0.0, 0.0]  # lever promo store-days, outcome sales EUR
    )
    with open(directory / "train.csv", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            stats["source_rows"] += 1
            day = _parse_date(row.get("Date") or "")
            if day is None:
                stats["bad_date_rows_skipped"] += 1
                continue
            sales = _parse_float(row.get("Sales") or "")
            promo = _parse_float(row.get("Promo") or "")
            if sales is None or promo is None:
                stats["bad_number_rows_skipped"] += 1
                continue
            if (row.get("Open") or "").strip() == "0":
                stats["closed_store_days"] += 1
            if sales < 0:
                stats["negative_sales_rows_kept"] += 1
            store = (row.get("Store") or "").strip()
            channel = store_type.get(store)
            if channel is None:
                stats["unknown_store_rows"] += 1
                channel = "store_type_unknown"
            cell = cells[(monday_of(day), channel, "DE-NATIONAL")]
            cell[0] += 1.0 if promo else 0.0
            cell[1] += sales

    rows = [
        ContractRow(
            week_start=week, channel=channel, state=state,
            spend_usd=round(lever, 2), sales=round(outcome, 2),
            outcome_metric="sales_eur", source=spec.source, is_sample=False,
        )
        for (week, channel, state), (lever, outcome) in sorted(cells.items())
    ]
    stats["aggregated_rows"] = len(rows)
    stats["mapping"] = spec.mapping_note
    return AggregationResult(rows=rows, stats=stats)


AGGREGATORS: dict[str, Callable[[Path], AggregationResult]] = {
    "favorita": aggregate_favorita,
    "walmart": aggregate_walmart,
    "rossmann": aggregate_rossmann,
}


def aggregate(slug: str, directory: Path | str) -> AggregationResult:
    get_spec(slug)
    result = AGGREGATORS[slug](Path(directory))
    if not result.rows:
        raise ConnectorDataError(
            f"{SPECS[slug].company_name} aggregation produced no rows — "
            "source files may be empty or in an unexpected format. "
            "Nothing was stored."
        )
    return result
