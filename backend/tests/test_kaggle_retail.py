"""Phase 2 Kaggle retail: aggregation, download honesty, scoping.

Fixtures are tiny synthetic files in the exact Kaggle formats, created
in tmp dirs by these tests. They are NOT Kaggle data and prove only
aggregation/loader/scoping logic — no dataset is claimed loaded.
"""

import dataclasses
import io
import time
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import auth as auth_flow
from app import main
from app.config import Settings
from app.connectors import kaggle_retail
from app.connectors.errors import ConnectorDataError, ConnectorNotConfigured
from app.contract import validate_rows
from app.db import connect, fetch_rows, list_workspaces
from app.load_retail import main as load_retail_main
from app.retail_workspace import load_retail_workspace


def _write(directory: Path, name: str, text: str) -> None:
    (directory / name).write_text(text, encoding="utf-8")


@pytest.fixture()
def favorita_dir(tmp_path):
    tmp_path = tmp_path / 'favorita_dir'
    tmp_path.mkdir()
    _write(tmp_path, "stores.csv",
           "store_nbr,city,state,type,cluster\n"
           "1,Quito,Pichincha,D,13\n"
           "2,Guayaquil,Guayas,A,1\n")
    _write(tmp_path, "train.csv",
           "id,date,store_nbr,family,sales,onpromotion\n"
           "1,2024-01-01,1,GROCERY I,10,2\n"
           "2,2024-01-02,1,GROCERY I,5,1\n"
           "3,2024-01-03,1,GROCERY I,-2,0\n"
           "4,2024-01-01,2,GROCERY I,7,0\n"
           "5,2024-01-01,1,BEVERAGES,20,4\n"
           "6,not-a-date,1,BEVERAGES,99,9\n"
           "7,2024-01-01,1,BEVERAGES,oops,1\n"
           "8,2024-01-01,99,BEVERAGES,3,1\n")
    return tmp_path


@pytest.fixture()
def walmart_dir(tmp_path):
    tmp_path = tmp_path / 'walmart_dir'
    tmp_path.mkdir()
    _write(tmp_path, "calendar.csv",
           "date,wm_yr_wk,weekday,wday,month,year,d\n"
           "2016-01-04,11101,Monday,2,1,2016,d_1\n"
           "2016-01-05,11101,Tuesday,3,1,2016,d_2\n"
           "2016-01-11,11102,Monday,2,1,2016,d_8\n")
    _write(tmp_path, "sales_train_validation.csv",
           "id,item_id,dept_id,cat_id,store_id,state_id,d_1,d_2,d_8\n"
           "a,FOODS_1_001,FOODS_1,FOODS,CA_1,CA,10,0,4\n"
           "b,FOODS_1_002,FOODS_1,FOODS,CA_1,CA,2,0,0\n")
    _write(tmp_path, "sell_prices.csv",
           "store_id,item_id,wm_yr_wk,sell_price\n"
           "CA_1,FOODS_1_001,11101,2.00\n"
           "CA_1,FOODS_1_002,11101,4.00\n"
           "CA_1,FOODS_1_001,11102,5.00\n")
    return tmp_path


@pytest.fixture()
def rossmann_dir(tmp_path):
    tmp_path = tmp_path / 'rossmann_dir'
    tmp_path.mkdir()
    _write(tmp_path, "store.csv",
           "Store,StoreType,Assortment,CompetitionDistance\n"
           "1,a,c,1000\n"
           "2,b,a,2000\n")
    _write(tmp_path, "train.csv",
           "Store,DayOfWeek,Date,Sales,Customers,Open,Promo,StateHoliday,SchoolHoliday\n"
           "1,1,2024-01-01,100,10,1,1,0,0\n"
           "1,2,2024-01-02,50,5,1,0,0,0\n"
           "1,3,2024-01-03,0,0,0,0,0,0\n"
           "2,1,2024-01-01,200,20,1,1,0,0\n")
    return tmp_path


def _settings(**kw):
    base = dict(
        database_path=":memory:", gcp_project=None,
        meta_access_token=None, meta_ad_account_id=None,
        google_ads_developer_token=None, google_ads_customer_id=None,
        google_ads_login_customer_id=None, meta_app_id=None,
        meta_app_secret=None, meta_oauth_redirect_uri=None,
        google_oauth_client_id=None, google_oauth_client_secret=None,
        google_oauth_redirect_uri=None, supabase_url=None,
        supabase_service_role_key=None, supabase_jwt_secret=None,
        kaggle_api_token=None, kaggle_username=None, kaggle_key=None,
        kaggle_data_dir=None,
    )
    base.update(kw)
    return Settings(**base)


# ------------------------------------------------------------- aggregation

def test_favorita_aggregation_known_sums(favorita_dir):
    result = kaggle_retail.aggregate("favorita", favorita_dir)
    by_key = {(r.channel, r.state): r for r in result.rows}
    grocery_pichincha = by_key[("grocery_i", "EC-PICHINCHA")]
    assert grocery_pichincha.week_start == date(2024, 1, 1)  # Monday
    assert grocery_pichincha.sales == 13  # 10 + 5 - 2 (returns kept)
    assert grocery_pichincha.spend_usd == 3  # promo item-days 2 + 1 + 0
    assert grocery_pichincha.outcome_metric == "units_sold"
    assert by_key[("grocery_i", "EC-GUAYAS")].sales == 7
    assert by_key[("beverages", "EC-PICHINCHA")].sales == 20
    assert by_key[("beverages", "EC-UNKNOWN")].sales == 3
    assert result.stats["negative_sales_rows_kept"] == 1
    assert result.stats["bad_date_rows_skipped"] == 1
    assert result.stats["bad_number_rows_skipped"] == 1
    assert result.stats["unknown_store_rows"] == 1
    spec = kaggle_retail.SPECS["favorita"]
    report = validate_rows(
        result.rows, known_channels=spec.known_channels,
        known_states=spec.known_states,
        known_state_prefixes=spec.known_state_prefixes,
    )
    assert report.is_valid
    assert not [w for w in report.warnings if w.code == "unknown_channel"]
    assert not [w for w in report.warnings if w.code == "unknown_state"]


def test_favorita_other_families_bucket(tmp_path):
    _write(tmp_path, "stores.csv",
           "store_nbr,city,state,type,cluster\n1,Quito,Pichincha,D,13\n")
    families = list(kaggle_retail.FAVORITA_FAMILIES[:10])
    lines = ["id,date,store_nbr,family,sales,onpromotion"]
    for i, fam in enumerate(families):
        # Decreasing sales: first 8 are top, last 2 bucket to other.
        lines.append(f"{i},2024-01-01,1,{fam},{100 - i * 10},1")
    _write(tmp_path, "train.csv", "\n".join(lines) + "\n")
    result = kaggle_retail.aggregate("favorita", tmp_path)
    channels = {r.channel for r in result.rows}
    assert "other_families" in channels
    other = next(r for r in result.rows if r.channel == "other_families")
    assert other.sales == 20 + 10
    assert len(channels) == 9


def test_walmart_aggregation_known_sums(walmart_dir):
    result = kaggle_retail.aggregate("walmart", walmart_dir)
    by_week = {r.week_start: r for r in result.rows}
    week1 = by_week[date(2016, 1, 4)]
    assert week1.channel == "foods_1" and week1.state == "CA"
    assert week1.sales == 12  # units 10 + 2
    # Baseline avg price (2+4+5)/3=3.6667; week avg 3.0;
    # lever = 12 * 0.6667 = 8.0 estimated discount dollars.
    assert week1.spend_usd == pytest.approx(8.0)
    week2 = by_week[date(2016, 1, 11)]
    assert week2.sales == 4
    assert week2.spend_usd == 0  # price above baseline: no discount


def test_rossmann_aggregation_no_invented_geography(rossmann_dir):
    result = kaggle_retail.aggregate("rossmann", rossmann_dir)
    assert {r.state for r in result.rows} == {"DE-NATIONAL"}
    by_channel = {r.channel: r for r in result.rows}
    assert by_channel["store_type_a"].sales == 150
    assert by_channel["store_type_a"].spend_usd == 1  # promo store-days
    assert by_channel["store_type_b"].sales == 200
    assert by_channel["store_type_a"].outcome_metric == "sales_eur"
    assert result.stats["closed_store_days"] == 1


def test_aggregation_missing_files_refused(tmp_path):
    with pytest.raises(ConnectorDataError, match="missing required"):
        kaggle_retail.aggregate("favorita", tmp_path)


# ---------------------------------------------------------------- download

def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_download_pending_credentials():
    with pytest.raises(ConnectorNotConfigured, match="KAGGLE_API_TOKEN"):
        kaggle_retail.download_competition(_settings(), "favorita")
    status = kaggle_retail.connector_status(_settings(), "favorita")
    assert status["status"] == "pending_credentials"
    assert status["configured"] is False


def test_download_rules_not_accepted(tmp_path):
    settings = _settings(kaggle_username="u", kaggle_key="k",
                         kaggle_data_dir=str(tmp_path))
    with pytest.raises(kaggle_retail.RulesNotAccepted, match="403"):
        kaggle_retail.download_competition(
            settings, "rossmann", transport=lambda url, h: (403, b""))
    with pytest.raises(ConnectorDataError, match="401"):
        kaggle_retail.download_competition(
            settings, "rossmann", transport=lambda url, h: (401, b""))


def test_download_extracts_required_files(tmp_path, rossmann_dir):
    body = _zip_bytes({
        "train.csv": (rossmann_dir / "train.csv").read_text(),
        "store.csv": (rossmann_dir / "store.csv").read_text(),
        "../evil.csv": "x",  # zip-slip attempt must be skipped
    })
    seen = {}

    def transport(url, headers):
        seen["url"] = url
        seen["auth"] = headers["Authorization"]
        return 200, body

    settings = _settings(kaggle_username="u", kaggle_key="secret-key",
                         kaggle_data_dir=str(tmp_path / "cache"))
    directory = kaggle_retail.download_competition(
        settings, "rossmann", transport=transport)
    assert "rossmann-store-sales" in seen["url"]
    assert "secret-key" not in seen["auth"]  # base64, never raw
    assert (directory / "train.csv").is_file()
    assert not (tmp_path / "evil.csv").exists()
    assert seen["auth"].startswith("Basic ")  # legacy username+key mode
    status = kaggle_retail.connector_status(settings, "rossmann")
    assert status["status"] == "ready"


def test_download_bearer_token_auth(tmp_path, rossmann_dir):
    """New-style KGAT token: Bearer header, no username needed."""
    body = _zip_bytes({
        "train.csv": (rossmann_dir / "train.csv").read_text(),
        "store.csv": (rossmann_dir / "store.csv").read_text(),
    })
    seen = {}

    def transport(url, headers):
        seen["auth"] = headers["Authorization"]
        return 200, body

    settings = _settings(kaggle_api_token="KGAT_test-token",
                         kaggle_data_dir=str(tmp_path / "cache"))
    assert kaggle_retail.missing_credentials(settings) == []
    directory = kaggle_retail.download_competition(
        settings, "rossmann", transport=transport)
    assert seen["auth"] == "Bearer KGAT_test-token"
    assert (directory / "train.csv").is_file()
    status = kaggle_retail.connector_status(settings, "rossmann")
    assert status["status"] == "ready"
    assert status["configured"] is True


def test_download_bearer_preferred_and_403_rules(tmp_path):
    """Token wins over legacy creds; 403 still maps to rules_not_accepted."""
    seen = {}

    def transport(url, headers):
        seen["auth"] = headers["Authorization"]
        return 403, b""

    settings = _settings(kaggle_api_token="KGAT_test-token",
                         kaggle_username="u", kaggle_key="k",
                         kaggle_data_dir=str(tmp_path))
    with pytest.raises(kaggle_retail.RulesNotAccepted, match="403"):
        kaggle_retail.download_competition(
            settings, "walmart", transport=transport)
    assert seen["auth"] == "Bearer KGAT_test-token"
    # Username without key (and no token) is still unconfigured.
    partial = _settings(kaggle_username="u")
    assert kaggle_retail.missing_credentials(partial) == ["KAGGLE_API_TOKEN"]
    assert kaggle_retail.connector_status(
        partial, "favorita")["status"] == "pending_credentials"


# ------------------------------------------------------------------ loader

def test_loader_dry_run_stores_nothing(favorita_dir):
    conn = connect(":memory:")
    result = load_retail_workspace(
        conn, _settings(), "favorita", data_dir=favorita_dir, dry_run=True)
    assert result["rows_stored"] == 0
    assert result["workspace_id"] is None
    assert list_workspaces(conn) == []
    assert result["quality"]["row_count"] > 0


def test_loader_stores_company_workspace_idempotently(favorita_dir):
    conn = connect(":memory:")
    first = load_retail_workspace(
        conn, _settings(), "favorita", data_dir=favorita_dir)
    second = load_retail_workspace(
        conn, _settings(), "favorita", data_dir=favorita_dir)
    assert first["workspace_id"] == second["workspace_id"]
    assert first["rows_stored"] == second["rows_stored"] > 0
    workspaces = list_workspaces(conn)
    assert len(workspaces) == 1
    ws = workspaces[0]
    assert ws["company_slug"] == "favorita"
    assert ws["name"] == "Favorita"
    assert ws["is_sample"] is False
    assert ws["lever_label"] == "Promotion item-days"
    assert ws["row_count"] == first["rows_stored"]
    rows = fetch_rows(conn, ws["id"], limit=1000)
    assert all(r.source == "kaggle_favorita" and not r.is_sample for r in rows)


def test_cli_dry_run_and_unconfigured(favorita_dir, tmp_path, capsys):
    db = str(tmp_path / "cli.db")
    code = load_retail_main([
        "--company", "favorita", "--data-dir", str(favorita_dir),
        "--dry-run", "--db", db,
    ])
    assert code == 0
    assert '"dry_run": true' in capsys.readouterr().out
    # Without credentials or data-dir: honest exit 2, nothing faked.
    code = load_retail_main(["--company", "walmart", "--db", db])
    assert code == 2
    assert "Not configured" in capsys.readouterr().err


# ----------------------------------------------------------------- scoping
SUPABASE_URL = "https://testproj.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
COMPANIES = {
    "favorita": "11111111-1111-1111-1111-111111111111",
    "walmart": "22222222-2222-2222-2222-222222222222",
    "rossmann": "33333333-3333-3333-3333-333333333333",
}
_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _token(sub, email):
    now = int(time.time())
    return jwt.encode(
        {"sub": sub, "email": email, "aud": "authenticated", "iss": ISSUER,
         "iat": now, "exp": now + 3600, "role": "authenticated"},
        _key, algorithm="RS256", headers={"kid": "test-key"},
    )


class FakeJWKClient:
    def get_signing_key_from_jwt(self, token):
        class K:
            key = _key.public_key()
        return K()


class FakeSupabase:
    """Tarash leads favorita+walmart; Meet leads rossmann."""

    def __init__(self):
        self.companies = [
            {"id": cid, "name": slug.title(), "slug": slug,
             "dataset_source": f"kaggle_{slug}"}
            for slug, cid in COMPANIES.items()
        ]
        self.memberships = [
            {"id": "m1", "company_id": COMPANIES["favorita"],
             "user_id": "tarash", "invited_email": "tarash@example.com",
             "role": "growth_leader", "status": "active",
             "created_at": "2026-12-11T00:00:00Z"},
            {"id": "m2", "company_id": COMPANIES["walmart"],
             "user_id": "tarash", "invited_email": "tarash@example.com",
             "role": "growth_leader", "status": "active",
             "created_at": "2026-12-11T00:00:00Z"},
            {"id": "m3", "company_id": COMPANIES["rossmann"],
             "user_id": "meet", "invited_email": "meet@example.com",
             "role": "growth_leader", "status": "active",
             "created_at": "2026-12-11T00:00:00Z"},
        ]

    def __call__(self, method, url, headers, body, timeout=None):
        parsed = urlparse(url)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path == "/rest/v1/companies":
            ids = qs["id"][0].removeprefix("in.(").removesuffix(")").split(",")
            return 200, [c for c in self.companies if c["id"] in ids]
        if path == "/rest/v1/memberships" and method == "GET":
            rows = self.memberships
            if "or" in qs:
                import re
                m = re.match(
                    r'\(user_id\.eq\.([^,]+),and\(invited_email\.eq\."([^"]+)",'
                    r'user_id\.is\.null\)\)', qs["or"][0])
                assert m, qs["or"][0]
                uid, email = m.groups()
                rows = [r for r in rows if r["user_id"] == uid
                        or (r["invited_email"] == email and r["user_id"] is None)]
            elif "user_id" in qs:
                rows = [r for r in rows
                        if r["user_id"] == qs["user_id"][0][3:]]
            out = [dict(r) for r in rows]
            if "companies(" in qs.get("select", [""])[0]:
                by_id = {c["id"]: c for c in self.companies}
                for r in out:
                    r["companies"] = by_id.get(r["company_id"])
            return 200, out
        return 404, {"message": f"unmocked {method} {path}"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # Fresh isolated DB: other modules unlink their temp DBs, which
    # would leave the shared connection read-only.
    from app.db import connect as db_connect
    from app.seed import seed_all

    path = str(tmp_path_factory.mktemp("retail") / "test.db")
    main._conn = db_connect(path)
    seed_all(main._conn)
    with TestClient(main.app) as c:
        yield c


@pytest.fixture()
def scoped(client, monkeypatch, favorita_dir, rossmann_dir):
    conn = main.get_conn()
    load_retail_workspace(conn, _settings(), "favorita", data_dir=favorita_dir)
    load_retail_workspace(conn, _settings(), "rossmann", data_dir=rossmann_dir)
    monkeypatch.setattr(main, "settings", dataclasses.replace(
        main.settings, supabase_url=SUPABASE_URL,
        supabase_service_role_key="test-service-key",
        supabase_jwt_secret=None, kaggle_api_token=None,
        kaggle_username=None, kaggle_key=None))
    auth_flow._clear_caches()
    monkeypatch.setattr(auth_flow, "_jwks_client", lambda s: FakeJWKClient())
    monkeypatch.setattr(auth_flow, "_transport", FakeSupabase())
    yield
    # Remove fixture company workspaces so other tests see a clean demo.
    conn.execute(
        "DELETE FROM contract_rows WHERE workspace_id IN "
        "(SELECT id FROM workspaces WHERE company_slug IS NOT NULL)")
    conn.execute("DELETE FROM connector_pulls WHERE workspace_id IN "
                 "(SELECT id FROM workspaces WHERE company_slug IS NOT NULL)")
    conn.execute("DELETE FROM workspaces WHERE company_slug IS NOT NULL")
    conn.commit()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_company_workspaces_scoped_by_membership(client, scoped):
    tarash = _token("tarash", "tarash@example.com")
    meet = _token("meet", "meet@example.com")

    tarash_ws = client.get("/api/workspaces", headers=_auth(tarash)).json()
    tarash_slugs = {w["company_slug"] for w in tarash_ws["workspaces"]}
    assert "favorita" in tarash_slugs and "rossmann" not in tarash_slugs
    # Signed-in member sees ONLY their companies — no trial/simulated
    # demo workspaces in the list/switcher (Dec 12 UX fix).
    assert all(w["company_slug"] for w in tarash_ws["workspaces"])
    assert not any(w["kind"] in ("trial_sample", "simulated")
                   for w in tarash_ws["workspaces"])

    meet_ws = client.get("/api/workspaces", headers=_auth(meet)).json()
    meet_slugs = {w["company_slug"] for w in meet_ws["workspaces"]}
    assert meet_slugs == {"rossmann"}

    # Signed-out visitor: demo workspaces only, companies hidden.
    anon_ws = client.get("/api/workspaces").json()
    assert all(not w["company_slug"] for w in anon_ws["workspaces"])
    assert any(w["kind"] == "trial_sample" for w in anon_ws["workspaces"])

    favorita_id = next(w["id"] for w in tarash_ws["workspaces"]
                       if w["company_slug"] == "favorita")
    rossmann_id = next(w["id"] for w in meet_ws["workspaces"]
                       if w["company_slug"] == "rossmann")
    # Own company summary works and carries honest lever labels.
    r = client.get(f"/api/workspaces/{favorita_id}/summary",
                   headers=_auth(tarash))
    assert r.status_code == 200
    assert r.json()["workspace"]["lever_label"] == "Promotion item-days"
    assert r.json()["quality"]["validation"]["is_valid"] is True
    # Other company's workspace is invisible (404, no existence leak).
    assert client.get(f"/api/workspaces/{rossmann_id}/summary",
                      headers=_auth(tarash)).status_code == 404
    assert client.get(f"/api/workspaces/{favorita_id}/summary",
                      headers=_auth(meet)).status_code == 404
    assert client.get(f"/api/workspaces/{favorita_id}/summary"
                      ).status_code == 404
    assert client.get(f"/api/workspaces/{favorita_id}/channel-truth",
                      headers=_auth(meet)).status_code == 404
    # Member opening a trial/simulated workspace directly (stale
    # ?workspace= link) gets 404, never demo rows; visitor still can.
    demo_ids = [w["id"] for w in anon_ws["workspaces"]
                if w["kind"] in ("trial_sample", "simulated")]
    assert demo_ids
    for demo_id in demo_ids:
        assert client.get(f"/api/workspaces/{demo_id}/summary",
                          headers=_auth(tarash)).status_code == 404
        assert client.get(f"/api/workspaces/{demo_id}/channel-truth",
                          headers=_auth(meet)).status_code == 404
        assert client.get(
            f"/api/workspaces/{demo_id}/summary").status_code == 200


def test_retail_load_endpoint_role_and_credential_honesty(client, scoped):
    tarash = _token("tarash", "tarash@example.com")
    meet = _token("meet", "meet@example.com")
    # Member + growth leader, but no Kaggle credentials: 503 pending.
    r = client.post("/api/companies/favorita/retail/load",
                    headers=_auth(tarash))
    assert r.status_code == 503
    assert r.json()["status"] == "pending_credentials"
    # Non-member cannot load another company.
    r = client.post("/api/companies/favorita/retail/load",
                    headers=_auth(meet))
    assert r.status_code == 403
    # Unknown company 404; unauthenticated 401.
    assert client.post("/api/companies/nope/retail/load",
                       headers=_auth(tarash)).status_code == 404
    assert client.post("/api/companies/favorita/retail/load"
                       ).status_code == 401
