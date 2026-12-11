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

import json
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
# JWKS clients are cached per project URL; PyJWKClient caches keys and
# refreshes on unknown kid. Tests monkeypatch _jwks_client.
_jwks_clients: dict[str, PyJWKClient] = {}


def _jwks_client(settings) -> PyJWKClient:
    url = settings.supabase_url.rstrip("/")
    if url not in _jwks_clients:
        _jwks_clients[url] = PyJWKClient(f"{url}/auth/v1/.well-known/jwks.json")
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
#   transport(method, url, headers, json_body) -> (status, parsed_json)
Transport = Callable[[str, str, dict, Optional[dict]], tuple[int, Any]]


def _urllib_transport(method: str, url: str, headers: dict, body: Optional[dict]):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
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
             prefer: Optional[str] = None) -> Any:
    require_configured(settings)
    url = f"{settings.supabase_url.rstrip('/')}{path}"
    headers = {
        "apikey": settings.supabase_service_role_key,
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    status, payload = _transport(method, url, headers, body)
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


def list_memberships_for_user(settings, user: AuthUser) -> list[dict]:
    """Memberships for this user, linking pending invites by email.

    An invited person has a membership row with invited_email set and
    user_id null. Their first authenticated call links it (user_id +
    status='active') — that is the moment the invite is accepted.
    """
    rows = _request(
        settings, "GET",
        f"/rest/v1/memberships?user_id=eq.{_q(user.id)}"
        "&select=id,company_id,user_id,invited_email,role,status,created_at",
    ) or []
    if user.email:
        pending = _request(
            settings, "GET",
            f"/rest/v1/memberships?invited_email=eq.{_q(user.email.lower())}"
            "&user_id=is.null"
            "&select=id,company_id,user_id,invited_email,role,status,created_at",
        ) or []
        for row in pending:
            updated = _request(
                settings, "PATCH",
                f"/rest/v1/memberships?id=eq.{_q(row['id'])}",
                {"user_id": user.id, "status": "active"},
                prefer="return=representation",
            )
            rows.extend(updated or [{**row, "user_id": user.id, "status": "active"}])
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
    companies = {c["id"]: c for c in list_companies(
        settings, sorted({m["company_id"] for m in memberships}))}
    return {
        "user": {"id": user.id, "email": user.email},
        "memberships": [
            {
                "id": m["id"],
                "role": m["role"],
                "status": m["status"],
                "company": companies.get(m["company_id"]),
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
    """company slug -> the user's role there (memberships auto-link)."""
    memberships = list_memberships_for_user(settings, user)
    companies = {c["id"]: c for c in list_companies(
        settings, sorted({m["company_id"] for m in memberships}))}
    roles: dict[str, str] = {}
    for m in memberships:
        company = companies.get(m["company_id"])
        if company and company.get("slug"):
            roles[company["slug"]] = m["role"]
    return roles
