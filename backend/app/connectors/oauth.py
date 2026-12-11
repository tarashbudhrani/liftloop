"""OAuth connect flow for Meta Ads and Google Ads.

Real scaffolding, honest states:

- ``/api/connectors/{provider}/oauth/start`` redirects the browser to the
  provider's real authorize URL when the operator has configured the app
  credentials (META_APP_ID / GOOGLE_OAUTH_CLIENT_ID). When they are not
  configured it returns a ``setup_required`` payload naming the missing
  environment variables — it never fakes a connection.
- ``/api/connectors/{provider}/oauth/callback`` validates the ``state``
  nonce issued at start, exchanges the authorization code for tokens at
  the provider's token endpoint, and stores the grant. A stored grant
  means "authorized, account selection / first pull pending" — connector
  status only becomes ``connected_live`` once real rows are stored.

Token storage note: grants are stored in the local SQLite DB for this
stage of the product. A production deployment must encrypt them at rest
(KMS/secret manager) — flagged here rather than hidden.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

from ..config import Settings

META_AUTHORIZE_URL = "https://www.facebook.com/v21.0/dialog/oauth"
META_TOKEN_URL = "https://graph.facebook.com/v21.0/oauth/access_token"
META_SCOPE = "ads_read"

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/adwords"

STATE_TTL_SECONDS = 600


@dataclass(frozen=True)
class ProviderOAuth:
    provider: str  # "meta" | "google"
    client_id: Optional[str]
    client_secret: Optional[str]
    redirect_uri: Optional[str]
    authorize_url: str
    token_url: str
    scope: str
    client_id_env: str
    client_secret_env: str
    redirect_uri_env: str


def provider_oauth(settings: Settings, provider: str) -> Optional[ProviderOAuth]:
    if provider == "meta":
        return ProviderOAuth(
            provider="meta",
            client_id=settings.meta_app_id,
            client_secret=settings.meta_app_secret,
            redirect_uri=settings.meta_oauth_redirect_uri,
            authorize_url=META_AUTHORIZE_URL,
            token_url=META_TOKEN_URL,
            scope=META_SCOPE,
            client_id_env="META_APP_ID",
            client_secret_env="META_APP_SECRET",
            redirect_uri_env="META_OAUTH_REDIRECT_URI",
        )
    if provider == "google":
        return ProviderOAuth(
            provider="google",
            client_id=settings.google_oauth_client_id,
            client_secret=settings.google_oauth_client_secret,
            redirect_uri=settings.google_oauth_redirect_uri,
            authorize_url=GOOGLE_AUTHORIZE_URL,
            token_url=GOOGLE_TOKEN_URL,
            scope=GOOGLE_SCOPE,
            client_id_env="GOOGLE_OAUTH_CLIENT_ID",
            client_secret_env="GOOGLE_OAUTH_CLIENT_SECRET",
            redirect_uri_env="GOOGLE_OAUTH_REDIRECT_URI",
        )
    return None


def missing_setup(cfg: ProviderOAuth) -> list[str]:
    """Env vars the operator still has to set before OAuth can start."""
    missing = []
    if not cfg.client_id:
        missing.append(cfg.client_id_env)
    if not cfg.client_secret:
        missing.append(cfg.client_secret_env)
    return missing


def default_redirect_uri(base_url: str, provider: str) -> str:
    return f"{base_url.rstrip('/')}/api/connectors/{provider}/oauth/callback"


def build_authorize_url(cfg: ProviderOAuth, redirect_uri: str, state: str) -> str:
    params: dict[str, str] = {
        "client_id": cfg.client_id or "",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": cfg.scope,
        "state": state,
    }
    if cfg.provider == "google":
        # Offline access so pulls can run without the user present.
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    return f"{cfg.authorize_url}?{urllib.parse.urlencode(params)}"


# --- state nonces (in-memory; single-instance service) ---------------------

_pending_states: dict[str, tuple[str, float]] = {}


def issue_state(provider: str) -> str:
    state = secrets.token_urlsafe(24)
    _pending_states[state] = (provider, time.time() + STATE_TTL_SECONDS)
    return state


def consume_state(provider: str, state: Optional[str]) -> bool:
    if not state:
        return False
    entry = _pending_states.pop(state, None)
    if entry is None:
        return False
    issued_for, expires_at = entry
    return issued_for == provider and time.time() <= expires_at


# --- token exchange ---------------------------------------------------------

# Injectable for tests: (url, form_fields) -> parsed JSON dict.
TokenTransport = Callable[[str, dict], dict]


def _http_token_transport(url: str, form: dict) -> dict:
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (fixed provider URLs)
        return json.loads(resp.read().decode())


def exchange_code(
    cfg: ProviderOAuth,
    code: str,
    redirect_uri: str,
    transport: TokenTransport = _http_token_transport,
) -> dict:
    form = {
        "client_id": cfg.client_id or "",
        "client_secret": cfg.client_secret or "",
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    return transport(cfg.token_url, form)


# --- grant storage ----------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_grants (
    provider TEXT PRIMARY KEY,
    access_token TEXT NOT NULL,
    refresh_token TEXT,
    token_type TEXT,
    expires_at REAL,
    granted_at REAL NOT NULL
)
"""


def store_grant(conn: sqlite3.Connection, provider: str, token_response: dict) -> None:
    conn.execute(_SCHEMA)
    expires_in = token_response.get("expires_in")
    conn.execute(
        """
        INSERT INTO oauth_grants
            (provider, access_token, refresh_token, token_type, expires_at, granted_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(provider) DO UPDATE SET
            access_token = excluded.access_token,
            refresh_token = COALESCE(excluded.refresh_token, oauth_grants.refresh_token),
            token_type = excluded.token_type,
            expires_at = excluded.expires_at,
            granted_at = excluded.granted_at
        """,
        (
            provider,
            token_response["access_token"],
            token_response.get("refresh_token"),
            token_response.get("token_type"),
            time.time() + float(expires_in) if expires_in else None,
            time.time(),
        ),
    )
    conn.commit()


def has_grant(conn: Optional[sqlite3.Connection], provider: str) -> bool:
    if conn is None:
        return False
    conn.execute(_SCHEMA)
    row = conn.execute(
        "SELECT 1 FROM oauth_grants WHERE provider = ?", (provider,)
    ).fetchone()
    return row is not None
