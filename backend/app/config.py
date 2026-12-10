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
    # public datasets). Until Tarash creates a free-tier project, the GA4
    # connector reports "not configured" instead of pretending to pull live data.
    gcp_project: str | None = (
        os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT") or None
    )
    ga4_dataset: str = os.environ.get(
        "GA4_BIGQUERY_DATASET",
        "bigquery-public-data.ga4_obfuscated_sample_ecommerce",
    )


settings = Settings()
