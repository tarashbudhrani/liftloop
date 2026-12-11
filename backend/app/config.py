"""Shared configuration. Secrets come from the environment, never from code."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_path: str = os.environ.get(
        "AGENT_DB_PATH",
        os.path.join(os.path.dirname(__file__), "..", "data", "agent.db"),
    )
    # A Google Cloud project is required to run BigQuery queries (even against
    # public datasets). Credentials come from the environment
    # (GOOGLE_APPLICATION_CREDENTIALS pointing at a service-account key file
    # stored outside the repo — never committed). Without a project set, the
    # GA4 connector reports "not configured" instead of pretending to pull.
    gcp_project: str | None = (
        os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT") or None
    )
    ga4_dataset: str = os.environ.get(
        "GA4_BIGQUERY_DATASET",
        "bigquery-public-data.ga4_obfuscated_sample_ecommerce",
    )
    # Meta Marketing API (Day 2 skeleton): needs a developer app, ads_read
    # App Review, business verification, and a client/test ad account.
    # Until both are set the connector reports pending, never fake data.
    meta_access_token: str | None = os.environ.get("META_ACCESS_TOKEN") or None
    meta_ad_account_id: str | None = os.environ.get("META_AD_ACCOUNT_ID") or None
    # Google Ads API (Day 2 skeleton): needs a developer token (access-level
    # approval), OAuth client + refresh token, and a customer account.
    google_ads_developer_token: str | None = (
        os.environ.get("GOOGLE_ADS_DEVELOPER_TOKEN") or None
    )
    google_ads_customer_id: str | None = (
        os.environ.get("GOOGLE_ADS_CUSTOMER_ID") or None
    )
    google_ads_login_customer_id: str | None = (
        os.environ.get("GOOGLE_ADS_LOGIN_CUSTOMER_ID") or None
    )
    # OAuth connect flow (operator-configured app credentials). When the
    # client id is unset, /api/connectors/{provider}/oauth/start returns a
    # setup-required state instead of pretending a connection exists.
    meta_app_id: str | None = os.environ.get("META_APP_ID") or None
    meta_app_secret: str | None = os.environ.get("META_APP_SECRET") or None
    meta_oauth_redirect_uri: str | None = (
        os.environ.get("META_OAUTH_REDIRECT_URI") or None
    )
    google_oauth_client_id: str | None = (
        os.environ.get("GOOGLE_OAUTH_CLIENT_ID") or None
    )
    google_oauth_client_secret: str | None = (
        os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET") or None
    )
    google_oauth_redirect_uri: str | None = (
        os.environ.get("GOOGLE_OAUTH_REDIRECT_URI") or None
    )
    # Where the OAuth callback sends the browser afterwards (the frontend).
    frontend_url: str = os.environ.get("FRONTEND_URL", "http://localhost:3000")
    # Supabase auth (Phase 1: companies + memberships + invite-by-email).
    # SUPABASE_URL is the project URL (https://<ref>.supabase.co).
    # SUPABASE_SERVICE_ROLE_KEY is a SECRET, server-only: it bypasses RLS
    # and sends invite emails via the Auth Admin API. Never expose it to
    # the frontend (the browser uses the publishable anon key instead).
    # SUPABASE_JWT_SECRET is only for legacy HS256 projects; newer
    # projects verify via JWKS and leave it unset. Without URL + service
    # key, auth endpoints return honest 503 setup_required.
    supabase_url: str | None = os.environ.get("SUPABASE_URL") or None
    supabase_service_role_key: str | None = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or None
    )
    supabase_jwt_secret: str | None = os.environ.get("SUPABASE_JWT_SECRET") or None
    # CORS: the Next.js frontend fetches this API server-side, so CORS is
    # not on the production path. It exists for direct browser calls (e.g.
    # API docs / local dev). Comma-separated origins; set CORS_ORIGINS to
    # the Vercel URL in production if browser calls are ever added.
    # Kaggle retail datasets (Phase 2: Favorita / Walmart M5 / Rossmann).
    # Credentials are the operator's own Kaggle API token, server-side
    # only, never logged or committed. Raw competition data is
    # non-commercial / no-redistribution: it is downloaded to the cache
    # dir at load time and only derived week-level aggregates are stored.
    # Preferred: new-style Kaggle API token (KGAT_...), sent as a Bearer
    # header. Legacy username+key (kaggle.json) basic auth still works.
    kaggle_api_token: str | None = os.environ.get("KAGGLE_API_TOKEN") or None
    kaggle_username: str | None = os.environ.get("KAGGLE_USERNAME") or None
    kaggle_key: str | None = os.environ.get("KAGGLE_KEY") or None
    kaggle_data_dir: str | None = os.environ.get("KAGGLE_DATA_DIR") or None
    cors_origins: tuple[str, ...] = tuple(
        o.strip()
        for o in os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
        if o.strip()
    )


settings = Settings()
