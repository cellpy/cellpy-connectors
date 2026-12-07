"""Connector failures a caller can distinguish without reading a stack trace."""

from __future__ import annotations


class ConnectorError(Exception):
    """Transport failure or an unexpected HTTP status.

    ``status_code`` is the HTTP status when the server answered, else ``None``
    (network failure, bad response body, missing configuration).
    """

    def __init__(self, message: str = "", *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class ConnectorCredentialsError(ConnectorError):
    """No secret was configured (argument, environment, or keyring)."""


class ConnectorAuthError(ConnectorError):
    """A secret was sent and the server rejected it."""


class ProcessingError(ConnectorError):
    """A test could not be processed (no raw files, no loader, file missing, ...)."""
