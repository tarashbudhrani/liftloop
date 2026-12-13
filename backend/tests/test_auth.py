"""Phase 1 Supabase auth: JWT verification, /api/me scoping, invites.

No live Supabase is touched: tokens are signed with a throwaway RSA
key and the JWKS lookup + REST transport are mocked. These tests prove
verification/role logic, not live Supabase behaviour.
"""

import dataclasses
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import auth as auth_flow
from app import main

SUPABASE_URL = "https://testproj.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
FAVORITA = "11111111-1111-1111-1111-111111111111"
WALMART = "22222222-2222-2222-2222-222222222222"

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(sub="user-1", email="lead@favorita.example", aud="authenticated",
               iss=ISSUER, exp_offset=3600):
    now = int(time.time())
    return jwt.encode(
        {"sub": sub, "email": email, "aud": aud, "iss": iss,
         "iat": now, "exp": now + exp_offset, "role": "authenticated"},
        _key, algorithm="RS256", headers={"kid": "test-key"},
    )


class FakeJWKClient:
    def get_signing_key_from_jwt(self, token):
        class K:
            key = _key.public_key()
        return K()


class FakeSupabase:
    """In-memory stand-in for PostgREST + Auth Admin invite."""

    def __init__(self):
        self.companies = [
            {"id": FAVORITA, "name": "Favorita", "slug": "favorita",
             "dataset_source": "kaggle_favorita"},
            {"id": WALMART, "name": "Walmart", "slug": "walmart",
             "dataset_source": "kaggle_m5_walmart"},
        ]
        self.memberships = [
            {"id": "m1", "company_id": FAVORITA, "user_id": "user-1",
             "invited_email": "lead@favorita.example",
             "role": "growth_leader", "status": "active",
             "created_at": "2026-12-11T00:00:00Z"},
            {"id": "m2", "company_id": WALMART, "user_id": None,
             "invited_email": "lead@favorita.example",
             "role": "analyst", "status": "invited",
             "created_at": "2026-12-11T00:00:00Z"},
            {"id": "m3", "company_id": FAVORITA, "user_id": "user-2",
             "invited_email": "analyst@favorita.example",
             "role": "analyst", "status": "active",
             "created_at": "2026-12-11T00:00:00Z"},
        ]
        self.invites_sent = []
        self.calls = []

    def __call__(self, method, url, headers, body, timeout=None):
        self.calls.append((method, urlparse(url).path))
        parsed = urlparse(url)
        path, qs = parsed.path, parse_qs(parsed.query)
        assert headers["Authorization"].startswith("Bearer ")
        if path == "/auth/v1/invite" and method == "POST":
            self.invites_sent.append(body)
            return 200, {"id": "invited-user", "email": body["email"]}
        if path == "/rest/v1/companies":
            ids = qs["id"][0].removeprefix("in.(").removesuffix(")").split(",")
            return 200, [c for c in self.companies if c["id"] in ids]
        if path == "/rest/v1/memberships" and method == "GET":
            rows = self.memberships
            if "or" in qs:
                # or=(user_id.eq.<id>,and(invited_email.eq."<email>",user_id.is.null))
                import re
                m = re.match(
                    r'\(user_id\.eq\.([^,]+),and\(invited_email\.eq\."([^"]+)",'
                    r'user_id\.is\.null\)\)', qs["or"][0])
                assert m, qs["or"][0]
                uid, email = m.groups()
                rows = [r for r in rows if r["user_id"] == uid
                        or (r["invited_email"] == email and r["user_id"] is None)]
            elif "user_id" in qs and qs["user_id"][0].startswith("eq."):
                rows = [r for r in rows if r["user_id"] == qs["user_id"][0][3:]]
            if "company_id" in qs:
                rows = [r for r in rows if r["company_id"] == qs["company_id"][0][3:]]
            out = [dict(r) for r in rows]
            if "companies(" in qs.get("select", [""])[0]:
                by_id = {c["id"]: c for c in self.companies}
                for r in out:
                    r["companies"] = by_id.get(r["company_id"])
            return 200, out
        if path == "/rest/v1/memberships" and method == "PATCH":
            mid = qs["id"][0][3:]
            for r in self.memberships:
                if r["id"] == mid:
                    r.update(body)
                    return 200, [dict(r)]
            return 200, []
        if path == "/rest/v1/memberships" and method == "POST":
            row = {"id": f"m{len(self.memberships)+1}", "user_id": None,
                   "created_at": "2026-12-11T00:00:00Z", **body}
            self.memberships.append(row)
            return 201, [dict(row)]
        return 404, {"message": f"unmocked {method} {path}"}


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:
        yield c


@pytest.fixture()
def configured(monkeypatch):
    auth_flow._clear_caches()
    fake = FakeSupabase()
    monkeypatch.setattr(main, "settings", dataclasses.replace(
        main.settings, supabase_url=SUPABASE_URL,
        supabase_service_role_key="test-service-key", supabase_jwt_secret=None))
    monkeypatch.setattr(auth_flow, "_jwks_client", lambda s: FakeJWKClient())
    monkeypatch.setattr(auth_flow, "_transport", fake)
    return fake


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------ unconfigured
def test_auth_status_unconfigured(client):
    body = client.get("/api/auth/status").json()
    assert body["configured"] is False
    assert "SUPABASE_URL" in body["missing_env"]


def test_me_unconfigured_is_setup_required(client):
    r = client.get("/api/me", headers=auth(make_token()))
    assert r.status_code == 503
    assert r.json()["detail"]["status"] == "setup_required"


def test_invite_unconfigured_is_setup_required(client):
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "a@b.example", "role": "analyst"},
                    headers=auth(make_token()))
    assert r.status_code == 503


# ------------------------------------------------------------ JWT checks
def test_me_missing_token_401(client, configured):
    assert client.get("/api/me").status_code == 401


def test_me_expired_token_401(client, configured):
    r = client.get("/api/me", headers=auth(make_token(exp_offset=-60)))
    assert r.status_code == 401


def test_me_wrong_audience_401(client, configured):
    r = client.get("/api/me", headers=auth(make_token(aud="anon")))
    assert r.status_code == 401


def test_me_wrong_issuer_401(client, configured):
    r = client.get("/api/me", headers=auth(
        make_token(iss="https://evil.example/auth/v1")))
    assert r.status_code == 401


def test_me_garbage_token_401(client, configured):
    assert client.get("/api/me", headers=auth("not-a-jwt")).status_code == 401


# ------------------------------------------------------------ /api/me scope
def test_me_returns_only_own_companies_and_links_invite(client, configured):
    r = client.get("/api/me", headers=auth(make_token()))
    assert r.status_code == 200
    body = r.json()
    assert body["user"]["email"] == "lead@favorita.example"
    by_slug = {m["company"]["slug"]: m for m in body["memberships"]}
    assert set(by_slug) == {"favorita", "walmart"}
    assert by_slug["favorita"]["role"] == "growth_leader"
    # Pending Walmart invite was linked + activated on first login.
    assert by_slug["walmart"]["status"] == "active"
    assert configured.memberships[1]["user_id"] == "user-1"


def test_me_user_without_memberships_sees_none(client, configured):
    r = client.get("/api/me", headers=auth(
        make_token(sub="user-9", email="nobody@example.com")))
    assert r.status_code == 200
    assert r.json()["memberships"] == []


# ------------------------------------------------------------ invite roles
def test_growth_leader_can_invite(client, configured):
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "New.Person@Example.com", "role": "analyst"},
                    headers=auth(make_token()))
    assert r.status_code == 200
    body = r.json()
    assert body["invite_email_sent"] is True
    assert configured.invites_sent[0]["email"] == "new.person@example.com"
    assert body["membership"]["status"] == "invited"
    assert body["membership"]["invited_email"] == "new.person@example.com"


def test_analyst_cannot_invite(client, configured):
    token = make_token(sub="user-2", email="analyst@favorita.example")
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "x@y.example", "role": "analyst"},
                    headers=auth(token))
    assert r.status_code == 403
    assert configured.invites_sent == []


def test_non_member_cannot_invite_or_list(client, configured):
    token = make_token(sub="user-9", email="nobody@example.com")
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "x@y.example", "role": "analyst"},
                    headers=auth(token))
    assert r.status_code == 403
    assert client.get(f"/api/companies/{FAVORITA}/members",
                      headers=auth(token)).status_code == 403


def test_member_can_list_members(client, configured):
    r = client.get(f"/api/companies/{FAVORITA}/members",
                   headers=auth(make_token()))
    assert r.status_code == 200
    emails = {m["invited_email"] for m in r.json()["members"]}
    assert emails == {"lead@favorita.example", "analyst@favorita.example"}


def test_invite_rejects_bad_role_and_email(client, configured):
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "x@y.example", "role": "superuser"},
                    headers=auth(make_token()))
    assert r.status_code == 422
    r = client.post(f"/api/companies/{FAVORITA}/invite",
                    json={"email": "not-an-email", "role": "analyst"},
                    headers=auth(make_token()))
    assert r.status_code == 422
    assert configured.invites_sent == []


# ------------------------------------------------- latency: cache/timeouts
def test_memberships_single_query_then_cached(client, configured):
    """One embedded REST query per user per TTL — not 3 per endpoint."""
    token = make_token()
    assert client.get("/api/me", headers=auth(token)).status_code == 200
    gets = [c for c in configured.calls if c[0] == "GET"]
    # 1 memberships GET (company embedded); the pending-invite PATCH is
    # the only other call, and only on first login.
    assert gets == [("GET", "/rest/v1/memberships")]
    configured.calls.clear()
    # Second render's endpoints hit the 60s cache: zero Supabase calls.
    assert client.get("/api/me", headers=auth(token)).status_code == 200
    assert client.get("/api/workspaces", headers=auth(token)).status_code == 200
    assert configured.calls == []


def test_jwks_client_has_ttl_and_short_timeout(monkeypatch):
    auth_flow._clear_caches()
    captured = {}

    class FakePyJWKClient:
        def __init__(self, uri, **kwargs):
            captured.update(uri=uri, **kwargs)

    monkeypatch.setattr(auth_flow, "PyJWKClient", FakePyJWKClient)
    settings = dataclasses.replace(
        main.settings, supabase_url=SUPABASE_URL,
        supabase_service_role_key="k", supabase_jwt_secret=None)
    auth_flow._jwks_client(settings)
    auth_flow._jwks_client(settings)  # cached per URL, no second client
    assert captured["lifespan"] == 600
    assert captured["timeout"] == 5
    assert captured["cache_jwk_set"] is True
    auth_flow._clear_caches()


def test_supabase_timeout_is_502_not_hang(client, configured, monkeypatch):
    def slow_transport(method, url, headers, body, timeout=None):
        assert timeout == auth_flow.REST_TIMEOUT_SECONDS
        raise TimeoutError("simulated slow Supabase")

    monkeypatch.setattr(auth_flow, "_transport", slow_transport)
    auth_flow._clear_caches()
    r = client.get("/api/me", headers=auth(make_token()))
    assert r.status_code == 502


def test_timing_header_present(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.headers["X-Response-Time-Ms"].isdigit()
