"""Supabase auth: JWT verification + companies/memberships/invites.

Phase 1 model: one platform, many client companies (Favorita, Walmart,
Rossmann). A signed-in user sees only companies they hold a membership
in. Invites are real: the backend calls the Supabase Auth Admin API
(service-role key, server-side only) which emails the invitee, and
records a membership row with status='invited'. On first login the
membership is linked to the user id and flipped to 'active'.

Honesty rules, same as the connectors:
- Nothing here fakes a login or an invite. Without SUPABASE_URL +
  SUPABASE_SERVICE_ROLE_KEY every auth endpoint returns 503
  setup_required naming the missing env vars.
- JWTs are verified cryptographically (JWKS asymmetric keys, or the
  legacy HS256 JWT secret when SUPABASE_JWT_SECRET is set) with issuer
  and audience checks. A token that fails any check is a 401.
- Role checks (who may invite) are enforced here in code; the
  service-role key bypasses RLS, so this module is the gate. RLS in
  supabase/migrations/0001_init.sql protects direct browser access.
"""

from __future__ import annotations

import copy
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional

import jwt
from jwt import PyJWKClient

ROLES = ("growth_leader", "analyst", "client_approver", "admin")
INVITER_ROLES = ("growth_leader", "admin")
AUDIENCE = "authenticated"


class AuthNotConfigured(Exception):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__(
            "Supabase auth is not configured on this deployment. "
            f"Set {', '.join(missing)} to enable sign-in and invites."
        )


class AuthError(Exception):
    """Token invalid/expired/wrong audience — always a 401, never a pass."""


class SupabaseUpstreamError(Exception):
    pass


@dataclass(frozen=True)
class AuthUser:
    id: str
    email: Optional[str]
    claims: dict


def missing_env(settings) -> list[str]:
    missing = []
    if not settings.supabase_url:
        missing.append("SUPABASE_URL")
    if not settings.supabase_service_role_key:
        missing.append("SUPABASE_SERVICE_ROLE_KEY")
    return missing


def require_configured(settings) -> None:
    missing = missing_env(settings)
    if missing:
        raise AuthNotConfigured(missing)


# ------------------------------------------------------------------ JWT
# JWKS clients are cached per project URL; PyJWKClient caches the key
# set and refreshes on unknown kid. The defaults are a trap on a slow
# free-tier host: lifespan=300s (refetch every 5 minutes) with a 30s
# fetch timeout, so one slow JWKS response can eat half the frontend's
# render budget and leave signed-in users on the loading skeleton.
# Cache for 10 minutes and cap the fetch at 5s — verification fails
# closed (401) instead of hanging. Tests monkeypatch _jwks_client.
JWKS_CACHE_TTL_SECONDS = 600
JWKS_FETCH_TIMEOUT_SECONDS = 5
_jwks_clients: dict[str, PyJWKClient] = {}


def _jwks_client(settings) -> PyJWKClient:
    url = settings.supabase_url.rstrip("/")
    if url not in _jwks_clients:
        _jwks_clients[url] = PyJWKClient(
            f"{url}/auth/v1/.well-known/jwks.json",
            cache_keys=True,
            cache_jwk_set=True,
            lifespan=JWKS_CACHE_TTL_SECONDS,
            timeout=JWKS_FETCH_TIMEOUT_SECONDS,
        )
    return _jwks_clients[url]


def verify_token(settings, token: str) -> AuthUser:
    """Verify a Supabase access token. Raises AuthError on any failure."""
    require_configured(settings)
    issuer = f"{settings.supabase_url.rstrip('/')}/auth/v1"
    try:
        if settings.supabase_jwt_secret:
            # Legacy projects sign with HS256 + the project JWT secret.
            claims = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                audience=AUDIENCE,
                issuer=issuer,
            )
        else:
            signing_key = _jwks_client(settings).get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience=AUDIENCE,
                issuer=issuer,
            )
    except jwt.PyJWTError as e:
        raise AuthError(f"Invalid or expired token: {e}") from e
    except Exception as e:  # JWKS fetch failure etc. — fail closed.
        raise AuthError(f"Could not verify token: {e}") from e
    if not claims.get("sub"):
        raise AuthError("Token has no subject (sub) claim.")
    return AuthUser(id=claims["sub"], email=claims.get("email"), claims=claims)


# ------------------------------------------------------- Supabase REST
# Transport is injectable so tests run against a mocked Supabase and no
# test ever claims live verification. Signature:
#   transport(method, url, headers, json_body, timeout=seconds)
#       -> (status, parsed_json)
# Every call carries a short timeout: a hung Supabase REST call must
# fail fast (502) rather than stack 20s waits across the several
# endpoints one page render touches.
REST_TIMEOUT_SECONDS = 5
INVITE_TIMEOUT_SECONDS = 15  # Auth Admin invite sends a real email.
Transport = Callable[..., tuple[int, Any]]


def _urllib_transport(method: str, url: str, headers: dict,
                      body: Optional[dict],
                      timeout: float = REST_TIMEOUT_SECONDS):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode() or "null"
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"message": raw[:300]}


_transport: Transport = _urllib_transport


def _request(settings, method: str, path: str, body: Optional[dict] = None,
             prefer: Optional[str] = None,
             timeout: float = REST_TIMEOUT_SECONDS) -> Any:
    require_configured(settings)
    url = f"{settings.supabase_url.rstrip('/')}{path}"
    headers = {
        "apikey": settings.supabase_service_role_key,
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    try:
        status, payload = _transport(method, url, headers, body, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        # Slow/hung upstream: fail fast as a 502, never hang the render.
        raise SupabaseUpstreamError(
            f"Supabase request timed out or unreachable ({method} {path}): {e}"
        ) from e
    if status >= 400:
        detail = ""
        if isinstance(payload, dict):
            detail = payload.get("message") or payload.get("msg") or payload.get("error") or ""
        raise SupabaseUpstreamError(
            f"Supabase request failed ({status}) {method} {path}: {detail}".strip()
        )
    return payload


def _q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


# Membership cache: one page render touches several endpoints
# (workspaces + summary/channel-truth + browser /api/me), and each
# used to re-run the same membership+company lookups against
# Supabase — 3 sequential REST calls per endpoint, 6+ per render.
# Now: ONE embedded query per user per TTL window. Trade-off,
# documented: a membership/role change (or a fresh invite for an
# already-signed-in user) can take up to the TTL to appear.
MEMBERSHIP_CACHE_TTL_SECONDS = 60
_membership_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_membership_cache_lock = threading.Lock()


def _clear_caches() -> None:
    """Drop JWKS + membership caches (tests; operator debugging)."""
    _jwks_clients.clear()
    with _membership_cache_lock:
        _membership_cache.clear()


def _fetch_memberships(settings, user: AuthUser) -> list[dict]:
    """One REST query: memberships (linked + pending-by-email) with
    their company embedded via the FK. Pending invites are linked
    (PATCH user_id + status='active') — first login accepts them."""
    select = (
        "id,company_id,user_id,invited_email,role,status,created_at,"
        "companies(id,name,slug,dataset_source)"
    )
    if user.email:
        # or=(user_id.eq.<id>,and(invited_email.eq."<email>",user_id.is.null))
        email = user.email.lower().replace('"', "")
        or_filter = (
            f'(user_id.eq.{user.id},'
            f'and(invited_email.eq."{email}",user_id.is.null))'
        )
        path = ("/rest/v1/memberships?or="
                + urllib.parse.quote(or_filter, safe="(),.")
                + f"&select={select}")
    else:
        path = (f"/rest/v1/memberships?user_id=eq.{_q(user.id)}"
                f"&select={select}")
    rows = _request(settings, "GET", path) or []
    for row in rows:
        if row.get("user_id") is None:
            updated = _request(
                settings, "PATCH",
                f"/rest/v1/memberships?id=eq.{_q(row['id'])}",
                {"user_id": user.id, "status": "active"},
                prefer="return=representation",
            )
            if updated:
                # PATCH representation has no embedded company; keep it.
                row.update({k: v for k, v in updated[0].items()
                            if k != "companies"})
            else:
                row["user_id"] = user.id
                row["status"] = "active"
    return rows


def list_memberships_for_user(settings, user: AuthUser) -> list[dict]:
    """Memberships for this user (company embedded), cached 60s.

    An invited person has a membership row with invited_email set and
    user_id null. Their first authenticated call links it (user_id +
    status='active') — that is the moment the invite is accepted.
    """
    key = (settings.supabase_url.rstrip("/"), user.id)
    now = time.monotonic()
    with _membership_cache_lock:
        hit = _membership_cache.get(key)
        if hit is not None and hit[0] > now:
            return copy.deepcopy(hit[1])
    rows = _fetch_memberships(settings, user)
    with _membership_cache_lock:
        _membership_cache[key] = (
            time.monotonic() + MEMBERSHIP_CACHE_TTL_SECONDS,
            copy.deepcopy(rows),
        )
    return rows


def list_companies(settings, company_ids: list[str]) -> list[dict]:
    if not company_ids:
        return []
    ids = ",".join(_q(c) for c in company_ids)
    return _request(
        settings, "GET",
        f"/rest/v1/companies?id=in.({ids})&select=id,name,slug,dataset_source",
    ) or []


def me_payload(settings, user: AuthUser) -> dict:
    memberships = list_memberships_for_user(settings, user)
    return {
        "user": {"id": user.id, "email": user.email},
        "memberships": [
            {
                "id": m["id"],
                "role": m["role"],
                "status": m["status"],
                "company": m.get("companies"),
            }
            for m in memberships
        ],
    }


def list_members(settings, user: AuthUser, company_id: str) -> list[dict]:
    memberships = list_memberships_for_user(settings, user)
    if not any(m["company_id"] == company_id for m in memberships):
        raise PermissionError("You are not a member of this company.")
    return _request(
        settings, "GET",
        f"/rest/v1/memberships?company_id=eq.{_q(company_id)}"
        "&select=id,user_id,invited_email,role,status,created_at"
        "&order=created_at.asc",
    ) or []


def invite_member(settings, user: AuthUser, company_id: str,
                  email: str, role: str) -> dict:
    """Send a real Supabase invite email + record the membership.

    Only growth_leader/admin members of that company may invite.
    """
    if role not in ROLES:
        raise ValueError(f"Unknown role {role!r}. Valid roles: {', '.join(ROLES)}")
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError(f"{email!r} does not look like an email address.")
    memberships = list_memberships_for_user(settings, user)
    mine = [m for m in memberships if m["company_id"] == company_id]
    if not mine:
        raise PermissionError("You are not a member of this company.")
    if not any(m["role"] in INVITER_ROLES and m["status"] == "active" for m in mine):
        raise PermissionError(
            "Only a growth leader or admin of this company can invite people."
        )
    # Company name rides along embedded in the membership rows; only
    # fall back to a lookup if the embed is missing.
    companies = [m["companies"] for m in mine if m.get("companies")]
    if not companies:
        companies = list_companies(settings, [company_id])
    if not companies:
        raise LookupError("Company not found.")
    # Real invite email via Supabase Auth Admin API. If the person
    # already has an account Supabase returns an error; we then still
    # record the membership so they see the company on next login.
    invite_sent = True
    invite_note = "Invite email sent by Supabase Auth."
    try:
        _request(
            settings, "POST", "/auth/v1/invite",
            {
                "email": email,
                "data": {"company": companies[0]["name"], "role": role},
            },
            timeout=INVITE_TIMEOUT_SECONDS,
        )
    except SupabaseUpstreamError as e:
        if "already" in str(e).lower() or "registered" in str(e).lower():
            invite_sent = False
            invite_note = (
                "That email already has a LiftLoop account; no new invite "
                "email was sent. The company will appear at their next sign-in."
            )
        else:
            raise
    rows = _request(
        settings, "POST", "/rest/v1/memberships",
        {
            "company_id": company_id,
            "invited_email": email,
            "role": role,
            "status": "invited",
            "invited_by": user.id,
        },
        prefer="return=representation,resolution=merge-duplicates",
    )
    return {
        "membership": (rows or [{}])[0],
        "invite_email_sent": invite_sent,
        "note": invite_note,
        "invited_at": int(time.time()),
    }


def user_company_roles(settings, user: AuthUser) -> dict[str, str]:
    """company slug -> the user's role there (memberships auto-link).

    Zero extra REST calls: the company is embedded in the single
    cached membership query.
    """
    roles: dict[str, str] = {}
    for m in list_memberships_for_user(settings, user):
        company = m.get("companies") or {}
        if company.get("slug"):
            roles[company["slug"]] = m["role"]
    return roles
