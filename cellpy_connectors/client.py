"""Small HTTP base for concrete connectors.

Subclasses implement endpoints. This class owns the session, timeouts,
retry on idempotent GETs, and the exception mapping.

Authentication is a hook, so token-based connectors reuse one request path:

- `ApiClientBase.auth_headers` adds headers (e.g. a bearer token) to every request.
- `ApiClientBase.refresh_auth` is called on a 401; returning ``True`` sends
  the request once more with fresh `auth_headers`.
- `ApiClientBase.raise_for_status` maps HTTP errors to connector errors;
  override it for connector-specific messages.

Requests never leave ``base_url``: a path or absolute URL that resolves to
another origin or outside the base path raises `ConnectorError`, so auth
headers are not sent elsewhere.
"""

from __future__ import annotations

from typing import Any, Protocol
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from cellpy_connectors.errors import ConnectorAuthError, ConnectorError

#: JSON as a connector's API sends it (objects, lists, numbers, strings, null).
#: Not modelled: each endpoint has its own shape, and callers pick the keys
#: they need. Used instead of a bare ``Any`` so signatures say what they carry.
JsonValue = Any

_RETRY_STATUSES = (429, 500, 502, 503, 504)
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SupportsRequest(Protocol):
    """``requests.Session`` or a test double with the same ``request`` method."""

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        """Send one HTTP request."""


class ApiClientBase:
    """HTTP client with a shared session.

    ``health_path`` is joined onto ``base_url`` by ``check_connection``.
    An empty path probes the base URL itself. Subclasses override the
    attribute or the method.
    """

    health_path: str = ""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 10.0,
        session: SupportsRequest | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.session = session if session is not None else _new_session()

    # -- hooks for subclasses ---------------------------------------------
    def auth_headers(self) -> dict[str, str]:
        """Headers that authenticate one request. Called before every send."""
        return {}

    def refresh_auth(self) -> bool:
        """Called once after a 401. Return ``True`` to retry with new `auth_headers`."""
        return False

    def raise_for_status(self, response: requests.Response, method: str, url: str) -> requests.Response:
        """Return ``response`` when it succeeded, else raise a connector error.

        401 and 403 become ``ConnectorAuthError``, other HTTP errors
        ``ConnectorError``; both carry ``status_code``.
        """
        status = response.status_code
        if status in (401, 403):
            snippet = (response.text or "").strip()[:200]
            detail = f" {snippet}" if snippet else ""
            raise ConnectorAuthError(
                f"Credentials rejected by {response.url} ({status}).{detail}",
                status_code=status,
            )
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            raise ConnectorError(f"HTTP {status} from {response.url}", status_code=status) from exc
        return response

    # -- transport ----------------------------------------------------------
    def url_for(self, path: str) -> str:
        """Absolute URL for ``path`` under ``base_url``. Refuses anything outside it."""
        url = urljoin(self.base_url, path.lstrip("/"))
        if not url.startswith(self.base_url):
            raise ConnectorError(f"Refusing to request {url}: it is outside {self.base_url}")
        return url

    def request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        """Send ``method`` to ``path`` under ``base_url``.

        Adds `auth_headers`; on a 401 asks `refresh_auth` once and retries if
        it says so. Errors are mapped by `raise_for_status`; network failures
        become ``ConnectorError``. POST is not retried by the session.
        """
        url = self.url_for(path)
        kwargs.setdefault("timeout", self.timeout)
        headers = dict(kwargs.pop("headers", None) or {})
        response = self._send(method, url, headers, kwargs)
        if response.status_code == 401 and self.refresh_auth():
            response = self._send(method, url, headers, kwargs)
        return self.raise_for_status(response, method, url)

    def check_connection(self) -> requests.Response:
        """GET ``health_path``. Raises the same errors as ``request``."""
        return self.request("GET", self.health_path)

    def _send(self, method: str, url: str, headers: dict[str, str], kwargs: dict[str, Any]) -> requests.Response:
        merged = {**headers, **self.auth_headers()}
        if merged:
            kwargs = {**kwargs, "headers": merged}
        try:
            return self.session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            raise ConnectorError(f"Request to {url} failed: {exc}") from exc


def _new_session() -> requests.Session:
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=_RETRY_STATUSES,
        allowed_methods=_IDEMPOTENT_METHODS,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
