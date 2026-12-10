"""Shared connector errors.

Every connector raises these typed errors instead of returning fake or
partial data: not-configured when credentials/access are absent, data-error
when source rows cannot be converted safely.
"""


class ConnectorNotConfigured(RuntimeError):
    """Raised when credentials/access needed for a live pull are absent."""


class ConnectorDataError(RuntimeError):
    """Raised when source data cannot be converted safely."""
