"""Per-request BatBase client from Bearer token / env (no Django ORM)."""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from cellpy_connectors.batbase.client import BatBaseClient
from cellpy_connectors.batbase.settings import MCP_TOKEN_ENV_VAR, BatBaseSettings
from cellpy_connectors.errors import ConnectorError

logger = logging.getLogger("cellpy_connectors.batbase_mcp")

TOKEN_ENV = MCP_TOKEN_ENV_VAR
PAGE_SIZE_MAX = 50
SUMMARY_MAX_ROWS = 50
RATE_LIMIT_PER_MINUTE = 60


class McpAuthError(ConnectorError):
    """No usable BatBase token for this MCP tool call."""


@dataclass
class _Bucket:
    count: int = 0
    window_start: float = field(default_factory=time.monotonic)


_RATE: dict[str, _Bucket] = {}


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def check_rate_limit(token: str) -> None:
    """Raise ``McpAuthError`` when the token exceeds the per-minute budget."""
    key = _token_key(token) if token else "anon"
    now = time.monotonic()
    bucket = _RATE.get(key)
    if bucket is None or now - bucket.window_start >= 60.0:
        _RATE[key] = _Bucket(count=1, window_start=now)
        return
    if bucket.count >= RATE_LIMIT_PER_MINUTE:
        raise McpAuthError(
            f"Rate limit exceeded ({RATE_LIMIT_PER_MINUTE}/min). Wait and retry."
        )
    bucket.count += 1


def resolve_bearer(headers: Mapping[str, str] | None) -> str | None:
    """Authorization Bearer from MCP HTTP headers, else process env tokens."""
    if headers:
        # Starlette / ASGI headers are often lower-case.
        raw = headers.get("authorization") or headers.get("Authorization") or ""
        if raw.lower().startswith("bearer "):
            token = raw[7:].strip()
            if token:
                return token
    return BatBaseSettings.from_env().mcp_token


def client_for(
    headers: Mapping[str, str] | None = None,
    *,
    base_url: str | None = None,
) -> BatBaseClient:
    """Build a read-only BatBase client for one tool call.

    Preference: request Bearer → ``BATBASE_MCP_TOKEN`` / ``CELLPY_BATBASE_TOKEN``
    → client-credentials via :class:`BatBaseClient` defaults.
    """
    bearer = resolve_bearer(headers)
    if bearer:
        check_rate_limit(bearer)
        return BatBaseClient(base_url, access_token=bearer, scope="read")
    # Fall back to client-credentials / anonymous (local AllowAny).
    check_rate_limit("")
    return BatBaseClient(base_url, scope="read")


def clamp_page_size(page_size: int | None, default: int = 20) -> int:
    size = default if page_size is None else int(page_size)
    size = max(size, 1)
    return min(size, PAGE_SIZE_MAX)


def audit(
    tool: str,
    *,
    status: str,
    latency_ms: float,
    rows: int | None = None,
    args: dict[str, Any] | None = None,
) -> None:
    """Structured audit line (no secrets)."""
    arg_hash = ""
    if args:
        blob = repr(sorted(args.items())).encode()
        arg_hash = hashlib.sha256(blob).hexdigest()[:12]
    logger.info(
        "tool=%s status=%s latency_ms=%.1f rows=%s args=%s",
        tool,
        status,
        latency_ms,
        rows if rows is not None else "-",
        arg_hash or "-",
    )
