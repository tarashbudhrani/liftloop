"""OAuth connect flow: honest setup_required, real authorize redirect,
state validation, code exchange + grant storage (transport mocked)."""

import dataclasses
import os
import tempfile
import urllib.parse

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.environ["AGENT_DB_PATH"] = path
    import importlib

    import app.config as config
    import app.main as main

    importlib.reload(config)
    main.settings = config.settings
    main._conn = None
    with TestClient(main.app, follow_redirects=False) as c:
        yield c
    os.unlink(path)


@pytest.fixture()
def configured(client, monkeypatch):
    import app.main as main

    main.settings = dataclasses.replace(
        main.settings,
        meta_app_id="meta-app-123",
        meta_app_secret="meta-secret",
        google_oauth_client_id="google-client-123",
        google_oauth_client_secret="google-secret",
        frontend_url="https://app.example.com",
    )
    yield
    import importlib

    import app.config as config

    main.settings = config.settings


def test_oauth_start_unconfigured_is_setup_required(client):
    for provider, env in [("meta", "META_APP_ID"), ("google", "GOOGLE_OAUTH_CLIENT_ID")]:
        r = client.get(f"/api/connectors/{provider}/oauth/start")
        assert r.status_code == 503
        body = r.json()
        assert body["status"] == "setup_required"
        assert env in body["missing_env"]


def test_oauth_start_unknown_provider_404(client):
    assert client.get("/api/connectors/tiktok/oauth/start").status_code == 404


def test_oauth_start_redirects_to_real_provider(client, configured):
    r = client.get("/api/connectors/meta/oauth/start")
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith("https://www.facebook.com/v21.0/dialog/oauth?")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    assert q["client_id"] == ["meta-app-123"]
    assert q["scope"] == ["ads_read"]
    assert q["state"][0]

    r = client.get("/api/connectors/google/oauth/start")
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    assert q["client_id"] == ["google-client-123"]
    assert q["access_type"] == ["offline"]
    assert "adwords" in q["scope"][0]


def test_oauth_callback_rejects_bad_state(client, configured):
    r = client.get(
        "/api/connectors/meta/oauth/callback",
        params={"code": "abc", "state": "forged"},
    )
    assert r.status_code == 302
    assert "result=bad_state" in r.headers["location"]


def test_oauth_callback_exchanges_and_stores_grant(client, configured, monkeypatch):
    import app.connectors.oauth as oauth
    import app.main as main

    seen = {}

    def fake_transport(url, form):
        seen["url"] = url
        seen["form"] = form
        return {
            "access_token": "tok-123",
            "refresh_token": "ref-123",
            "token_type": "Bearer",
            "expires_in": 3600,
        }

    monkeypatch.setattr(oauth, "_http_token_transport", fake_transport)
    # exchange_code default arg binds the original function; patch via main path
    orig_exchange = oauth.exchange_code
    monkeypatch.setattr(
        oauth,
        "exchange_code",
        lambda cfg, code, redirect_uri: orig_exchange(
            cfg, code, redirect_uri, transport=fake_transport
        ),
    )

    start = client.get("/api/connectors/google/oauth/start")
    q = urllib.parse.parse_qs(urllib.parse.urlparse(start.headers["location"]).query)
    state = q["state"][0]

    r = client.get(
        "/api/connectors/google/oauth/callback",
        params={"code": "auth-code-1", "state": state},
    )
    assert r.status_code == 302
    assert r.headers["location"] == (
        "https://app.example.com/connections?connect=google&result=authorized"
    )
    assert seen["url"] == "https://oauth2.googleapis.com/token"
    assert seen["form"]["code"] == "auth-code-1"
    assert oauth.has_grant(main.get_conn(), "google") is True

    # Registry now reports authorized (but not connected_live: no rows yet).
    by_id = {c["id"]: c for c in client.get("/api/connectors").json()["connectors"]}
    assert by_id["google_ads"]["oauth"]["authorized"] is True
    assert by_id["google_ads"]["oauth"]["configured"] is True
    assert by_id["google_ads"]["status"] != "connected_live"
    assert by_id["meta_ads"]["oauth"]["authorized"] is False


def test_connectors_expose_oauth_state(client):
    by_id = {c["id"]: c for c in client.get("/api/connectors").json()["connectors"]}
    assert by_id["sample_trial"]["oauth"] is None
    assert by_id["ga4_bigquery"]["oauth"] is None
    assert by_id["meta_ads"]["oauth"]["start_path"] == "/api/connectors/meta/oauth/start"
