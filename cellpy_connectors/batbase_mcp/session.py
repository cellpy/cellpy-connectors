"""Old import path; the code moved to `cellpy_connectors.batbase.mcp.session` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.mcp.session import (
    PAGE_SIZE_MAX,
    RATE_LIMIT_PER_MINUTE,
    SUMMARY_MAX_ROWS,
    TOKEN_ENV,
    McpAuthError,
    RateLimiter,
    audit,
    check_rate_limit,
    clamp_page_size,
    client_for,
    resolve_bearer,
)

warn_moved("cellpy_connectors.batbase_mcp.session", "cellpy_connectors.batbase.mcp.session")

__all__ = [
    "PAGE_SIZE_MAX",
    "RATE_LIMIT_PER_MINUTE",
    "SUMMARY_MAX_ROWS",
    "TOKEN_ENV",
    "McpAuthError",
    "RateLimiter",
    "audit",
    "check_rate_limit",
    "clamp_page_size",
    "client_for",
    "resolve_bearer",
]
