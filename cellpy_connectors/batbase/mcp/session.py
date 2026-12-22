"""The BatBase client for one MCP call: whose credentials it uses.

Over stdio the user's own program started the server, so it uses the user's
credentials: a token or a client id and secret from the settings, else a
sign-in with the browser. Over HTTP anyone who can reach the port can call, so
a call must bring its own Bearer token.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from cellpy_connectors.batbase.browser_login import BrowserBatBaseClient, BrowserSession
from cellpy_connectors.batbase.client import (
    CLIENT_ID_FIELD,
    CLIENT_SECRET_FIELD,
    BatBaseClient,
    resolve_base_url,
)
from cellpy_connectors.batbase.settings import MCP_SHARE_CREDENTIALS_ENV_VAR, MCP_TOKEN_ENV_VAR, BatBaseSettings
from cellpy_connectors.credentials import resolve_secret
from cellpy_connectors.errors import ConnectorCredentialsError, ConnectorError

logger = logging.getLogger("cellpy_connectors.batbase.mcp")

TOKEN_ENV = MCP_TOKEN_ENV_VAR
PAGE_SIZE_MAX = 50
RATE_LIMIT_PER_MINUTE = 60


class McpAuthError(ConnectorError):
    """No usable BatBase token for this MCP tool call."""


@dataclass
class _Bucket:
    count: int = 0
    window_start: float = field(default_factory=time.monotonic)


class RateLimiter:
    """Per-token request budget in fixed windows (default 60 per minute).

    Thread-safe. Each check first drops buckets whose window has ended, so
    memory is bounded by the tokens seen in the last window. Tokens are kept
    only as a short hash; calls without a token share one ``"anon"`` budget.
    """

    def __init__(
        self,
        limit: int = RATE_LIMIT_PER_MINUTE,
        window: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._buckets)

    def check(self, token: str) -> None:
        """Count one call for ``token``; raise ``McpAuthError`` when its budget is spent."""
        key = _token_key(token) if token else "anon"
        with self._lock:
            now = self._clock()
            self._prune(now)
            bucket = self._buckets.get(key)
            if bucket is None:
                self._buckets[key] = _Bucket(count=1, window_start=now)
                return
            if bucket.count >= self.limit:
                raise McpAuthError(f"Rate limit exceeded ({self.limit}/min). Wait and retry.")
            bucket.count += 1

    def _prune(self, now: float) -> None:
        expired = [key for key, bucket in self._buckets.items() if now - bucket.window_start >= self.window]
        for key in expired:
            del self._buckets[key]


_LIMITER = RateLimiter()


def _token_key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def check_rate_limit(token: str) -> None:
    """Raise ``McpAuthError`` when the token exceeds the per-minute budget."""
    _LIMITER.check(token)


def resolve_bearer(headers: Mapping[str, str] | None) -> str | None:
    """The caller's Bearer token over HTTP (``headers`` given), else this program's own token.

    Over HTTP a call without a token is refused, unless
    ``BATBASE_MCP_SHARE_CREDENTIALS`` lets callers act as the server's user.
    """
    settings = BatBaseSettings.from_env()
    if headers is not None:
        # Starlette / ASGI headers are often lower-case.
        raw = headers.get("authorization") or headers.get("Authorization") or ""
        if raw.lower().startswith("bearer "):
            token = raw[7:].strip()
            if token:
                return token
        if not settings.mcp_share_credentials:
            raise McpAuthError(
                "This BatBase MCP server needs your own token: send 'Authorization: Bearer <token>'. "
                f"Whoever runs it only for themselves can set {MCP_SHARE_CREDENTIALS_ENV_VAR}=1."
            )
    return settings.mcp_token


class _BrowserSignIns:
    """The browser sign-ins of this process, one per address and scope; off until `enable`."""

    def __init__(self) -> None:
        self.enabled = False
        self._sessions: dict[tuple[str, str], BrowserSession] = {}
        self._lock = threading.Lock()

    def session(self, base_url: str, scope: str) -> BrowserSession:
        with self._lock:
            key = (base_url, scope)
            if key not in self._sessions:
                self._sessions[key] = BrowserSession(base_url, scope)
            return self._sessions[key]


_BROWSER = _BrowserSignIns()


def enable_browser_sign_in() -> None:
    """Let `client_for` open the browser. Only for a server on the user's own computer (stdio)."""
    _BROWSER.enabled = True


def has_client_credentials() -> bool:
    """Whether a client id or secret is configured (one alone counts, so its error is shown)."""
    for credential in (CLIENT_ID_FIELD, CLIENT_SECRET_FIELD):
        try:
            resolve_secret(None, credential)
        except ConnectorCredentialsError:
            continue
        return True
    return False


def guide_client() -> BatBaseClient:
    """A client without credentials, for BatBase's public pages (guides, ``llms.txt``).

    Clients list the guides as they connect; that must not open the browser.
    """
    return BatBaseClient(anonymous=True)


def client_for(
    headers: Mapping[str, str] | None = None,
    *,
    base_url: str | None = None,
) -> BatBaseClient:
    """Build a read-only BatBase client for one tool call.

    Preference: request Bearer → ``BATBASE_MCP_TOKEN`` / ``CELLPY_BATBASE_TOKEN``
    → client id and secret (settings or keyring) → the browser, on stdio.
    Over HTTP only the first, see `resolve_bearer`.
    """
    scope = client_scope()
    bearer = resolve_bearer(headers)
    if bearer:
        check_rate_limit(bearer)
        return BatBaseClient(base_url, access_token=bearer, scope=scope)
    check_rate_limit("")
    if headers is None and _BROWSER.enabled and not has_client_credentials():
        return BrowserBatBaseClient(_BROWSER.session(resolve_base_url(base_url), scope))
    return BatBaseClient(base_url, scope=scope)


def client_scope() -> str:
    """``read draft`` when draft tools are on (``BATBASE_MCP_ALLOW_DRAFTS``), else ``read``."""
    return "read draft" if BatBaseSettings.from_env().mcp_allow_drafts else "read"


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
