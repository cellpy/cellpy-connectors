"""BatBase connector: client, metadata source, processing, CLI and MCP server.

Everything BatBase-specific lives in this package; connector-neutral cellpy
processing is in `cellpy_connectors.processing`. This module re-exports the
client API, so ``from cellpy_connectors.batbase import BatBaseClient`` keeps
working.
"""

from __future__ import annotations

from cellpy_connectors.batbase.client import (
    API_PREFIX,
    CLIENT_ID_FIELD,
    CLIENT_SECRET_FIELD,
    CONNECTOR_NAME,
    DEFAULT_SCOPE,
    EXPIRY_MARGIN,
    SPEC,
    TOKEN_PATH,
    BatBaseAuthError,
    BatBaseClient,
    api_path,
    resolve_base_url,
)
from cellpy_connectors.batbase.settings import DEFAULT_URL, TOKEN_ENV_VAR, URL_ENV_VAR

__all__ = [
    "API_PREFIX",
    "CLIENT_ID_FIELD",
    "CLIENT_SECRET_FIELD",
    "CONNECTOR_NAME",
    "DEFAULT_SCOPE",
    "DEFAULT_URL",
    "EXPIRY_MARGIN",
    "SPEC",
    "TOKEN_ENV_VAR",
    "TOKEN_PATH",
    "URL_ENV_VAR",
    "BatBaseAuthError",
    "BatBaseClient",
    "api_path",
    "resolve_base_url",
]
