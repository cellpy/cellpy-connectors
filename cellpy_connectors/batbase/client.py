"""BatBase connector: OAuth2 client-credentials transport and a read passthrough.

BatBase (IFE's Django app for cell-testing metadata) mounts django-oauth-toolkit
at ``/o/`` and a DRF API at ``/api/``. Scripts authenticate with the
client-credentials grant: ``POST /o/token/`` with the client id/secret as HTTP
Basic auth, then ``Authorization: Bearer <token>`` on every API call. Tokens
are short-lived and there is no refresh token, so this client caches the token
in memory and fetches a fresh one when it expires or is rejected.

Credentials follow the connector-base precedence: explicit argument, then
``CELLPY_BATBASE_CLIENT_ID`` / ``CELLPY_BATBASE_CLIENT_SECRET``, then the OS
keyring (filled by ``cellpy connectors configure batbase``). The host comes
from the ``base_url`` argument, else ``CELLPY_BATBASE_URL``, else the local
dev server. A local dev server accepts anonymous reads; pass
``anonymous=True`` to skip authentication there.

Examples:
    ```python
    from cellpy_connectors.batbase.client import BatBaseClient

    bb = BatBaseClient("https://d1-odin-01.ad.ife.no")
    tags = bb.get("test-cellpy-tag", search="SAL_010")
    for row in bb.get_all("project"):
        print(row["name"])
    ```
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import requests
from pydantic import SecretStr

from cellpy_connectors.batbase.settings import BatBaseSettings
from cellpy_connectors.client import ApiClientBase, JsonValue, SupportsRequest
from cellpy_connectors.credentials import CredentialField, resolve_secret
from cellpy_connectors.errors import (
    ConnectorAuthError,
    ConnectorCredentialsError,
    ConnectorError,
)
from cellpy_connectors.registry import ConnectorSpec

if TYPE_CHECKING:  # pragma: no cover
    import typer

CONNECTOR_NAME = "batbase"
TOKEN_PATH = "o/token/"
API_PREFIX = "api/"
DEFAULT_SCOPE = "read"

#: Seconds before ``expires_in`` elapses at which the token is treated as stale.
EXPIRY_MARGIN = 60.0

_KEYRING_SERVICE = "cellpy-connectors/batbase"

CLIENT_ID_FIELD = CredentialField(
    name="BatBase client id",
    env_var="CELLPY_BATBASE_CLIENT_ID",
    keyring_service=_KEYRING_SERVICE,
    keyring_username="client_id",
    prompt="BatBase client id",
)
CLIENT_SECRET_FIELD = CredentialField(
    name="BatBase client secret",
    env_var="CELLPY_BATBASE_CLIENT_SECRET",
    keyring_service=_KEYRING_SERVICE,
    keyring_username="client_secret",
    prompt="BatBase client secret",
)



def _cli() -> typer.Typer:
    """``cellpy connectors batbase …``; imported only when the CLI is built."""
    from cellpy_connectors.batbase.cli import build_app

    return build_app()


#: Registered through the ``cellpy_connectors.connectors`` entry point (pyproject.toml).
SPEC = ConnectorSpec(name=CONNECTOR_NAME, fields=(CLIENT_ID_FIELD, CLIENT_SECRET_FIELD), cli=_cli)


class BatBaseAuthError(ConnectorAuthError):
    """No BatBase credentials are configured, or BatBase rejected them."""


@dataclass(frozen=True, slots=True)
class _Token:
    access_token: str
    expires_at: float  # time.monotonic() seconds

    def is_fresh(self, now: float) -> bool:
        return now < self.expires_at - EXPIRY_MARGIN


def resolve_base_url(base_url: str | None = None) -> str:
    """``base_url`` argument, else ``CELLPY_BATBASE_URL``, else the dev server."""
    return (base_url or BatBaseSettings.from_env().url).rstrip("/")


def api_path(endpoint: str) -> str:
    """Normalise ``endpoint`` to a DRF path under ``api/``.

    ``"test-cellpy-tag"``, ``"/test-cellpy-tag/"`` and ``"api/test-cellpy-tag"``
    all give ``"api/test-cellpy-tag/"``. A trailing slash is added because DRF
    routers redirect without it. Query strings are left alone.
    """
    path, sep, query = endpoint.partition("?")
    path = path.strip().lstrip("/")
    if not path.startswith(API_PREFIX.rstrip("/")):
        path = API_PREFIX + path
    if not path.endswith("/"):
        path += "/"
    return path + sep + query


class BatBaseClient(ApiClientBase):
    """HTTP client for the BatBase API with transparent bearer-token handling.

    Args:
        base_url: BatBase host (scheme + host [+ port]); see `resolve_base_url`.
        client_id / client_secret: explicit credentials; normally left ``None``
            so the environment or the keyring is used.
        scope: OAuth2 scope requested for the token. ``"read"`` by default;
            ``"read write"`` needs membership of BatBase's ``api-write`` group.
        anonymous: skip authentication entirely (local dev server).
        access_token: a bearer token issued elsewhere; default
            ``$CELLPY_BATBASE_TOKEN``. When set, client credentials are not
            used and the token is never refreshed.
        timeout / session: see `ApiClientBase`.

    Raises:
        BatBaseAuthError: on the first authenticated request when no
            credentials are configured, or when BatBase rejects them.
    """

    health_path = API_PREFIX

    def __init__(
        self,
        base_url: str | None = None,
        *,
        client_id: str | SecretStr | None = None,
        client_secret: str | SecretStr | None = None,
        scope: str = DEFAULT_SCOPE,
        anonymous: bool = False,
        access_token: str | None = None,
        timeout: float = 10.0,
        session: SupportsRequest | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(resolve_base_url(base_url), timeout=timeout, session=session)
        self._static_token = access_token or BatBaseSettings.from_env().token
        self._client_id = client_id
        self._client_secret = client_secret
        self.scope = scope
        self.anonymous = anonymous
        self._clock = clock
        self._token: _Token | None = None

    # -- auth -------------------------------------------------------------
    def credentials(self) -> tuple[SecretStr, SecretStr]:
        """Resolved (client id, client secret). Raises `BatBaseAuthError` if unset."""
        try:
            client_id = resolve_secret(self._client_id, CLIENT_ID_FIELD)
            client_secret = resolve_secret(self._client_secret, CLIENT_SECRET_FIELD)
        except ConnectorCredentialsError as exc:
            raise BatBaseAuthError(
                "No BatBase credentials configured. Create an API client in BatBase "
                "(user menu -> API credentials), then run "
                "`cellpy connectors configure batbase` or set "
                f"{CLIENT_ID_FIELD.env_var} and {CLIENT_SECRET_FIELD.env_var}."
            ) from exc
        return client_id, client_secret

    def fetch_token(self) -> str:
        """Request a new access token from ``o/token/`` and cache it."""
        client_id, client_secret = self.credentials()
        url = self.base_url + TOKEN_PATH
        try:
            response = self.session.request(
                "POST",
                url,
                auth=(client_id.get_secret_value(), client_secret.get_secret_value()),
                data={"grant_type": "client_credentials", "scope": self.scope},
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise ConnectorError(f"Token request to {url} failed: {exc}") from exc
        if response.status_code in (400, 401, 403):
            raise BatBaseAuthError(
                f"BatBase rejected the client credentials at {url} "
                f"({response.status_code}): {(response.text or '').strip()[:200]}. "
                "Check the client id/secret (rotate it in BatBase if lost) and "
                f"that the scope {self.scope!r} is allowed for your user.",
                status_code=response.status_code,
            )
        self.raise_for_status(response, "POST", url)
        try:
            payload = response.json()
            access_token = payload["access_token"]
            expires_in = float(payload.get("expires_in", 36000))
        except (ValueError, KeyError, TypeError) as exc:
            raise ConnectorError(f"Unexpected token response from {url}: {exc}") from exc
        self._token = _Token(access_token, self._clock() + expires_in)
        return access_token

    def token(self) -> str:
        """A fresh access token (cached until close to expiry)."""
        if self._static_token:
            return self._static_token
        now = self._clock()
        if self._token is not None and self._token.is_fresh(now):
            return self._token.access_token
        return self.fetch_token()

    def invalidate_token(self) -> None:
        """Forget the cached token so the next call fetches a new one."""
        self._token = None

    # -- ApiClientBase hooks ----------------------------------------------
    def auth_headers(self) -> dict[str, str]:
        """Bearer token on every request, unless anonymous."""
        return {} if self.anonymous else {"Authorization": f"Bearer {self.token()}"}

    def refresh_auth(self) -> bool:
        """Token revoked or the secret rotated mid-session: one fresh token, one retry.

        Not for anonymous access or a token issued elsewhere (it cannot be refreshed).
        """
        if self.anonymous or self._static_token:
            return False
        self.invalidate_token()
        return True

    def raise_for_status(self, response: requests.Response, method: str, url: str) -> requests.Response:
        """401/403 become `BatBaseAuthError` with BatBase's hints; the rest as in the base."""
        if response.status_code in (401, 403):
            hint = " (anonymous access; this host requires a token)" if self.anonymous else ""
            raise BatBaseAuthError(
                f"BatBase refused {method} {url} ({response.status_code}){hint}: "
                f"{(response.text or '').strip()[:200]}",
                status_code=response.status_code,
            )
        return super().raise_for_status(response, method, url)

    # -- read passthrough -------------------------------------------------
    def get(self, endpoint: str, **params: Any) -> JsonValue:
        """GET one API endpoint and return the decoded JSON.

        ``endpoint`` is a resource under ``api/`` (``"test-cellpy-tag"``,
        ``"project/12"``); keyword arguments become the query string
        (``search="SAL"``, ``page=2``). Returns whatever the endpoint returns —
        a DRF page (``{"count", "next", "previous", "results"}``), a list, or
        one object.
        """
        response = self.request("GET", api_path(endpoint), params=params or None)
        try:
            return response.json()
        except ValueError as exc:
            raise ConnectorError(f"Non-JSON response from {response.url}") from exc

    def get_text(self, path: str) -> str:
        """GET a non-API page under the host (``"llms.txt"``, ``"help/cellpy-setup.md"``) as text.

        Used for BatBase's guides and ``/llms.txt``; ``path`` is relative to
        the host root, not to ``api/``.
        """
        return self.request("GET", path.lstrip("/")).text

    def post(self, endpoint: str, payload: JsonValue) -> JsonValue:
        """POST JSON to one API endpoint and return the decoded JSON.

        Needs a token with the ``write`` scope (``scope="read write"``). Not
        retried: BatBase writes are not all idempotent.
        """
        response = self.request("POST", api_path(endpoint), json=payload)
        try:
            return response.json()
        except ValueError as exc:
            raise ConnectorError(f"Non-JSON response from {response.url}") from exc

    def post_drafts(self, rows: list[Any], *, preview: bool) -> JsonValue:
        """POST rows to BatBase's draft API (``api/drafts/``, BatBase #1440).

        Needs a token with the ``draft`` scope (``scope="read draft"``). A 400
        is returned as JSON (it names the bad row and its field errors), not
        raised; other errors raise as in `request`. Not retried.
        """
        path = api_path("drafts/preview" if preview else "drafts")
        url = self.url_for(path)
        kwargs: dict[str, Any] = {"json": {"rows": rows}, "timeout": self.timeout}
        response = self._send("POST", url, {}, kwargs)
        if response.status_code == 401 and self.refresh_auth():
            response = self._send("POST", url, {}, kwargs)
        if response.status_code != 400:
            self.raise_for_status(response, "POST", url)
        try:
            return response.json()
        except ValueError as exc:
            raise ConnectorError(f"Non-JSON response from {response.url}") from exc

    def get_cycle_summary(self, test: int, **params: Any) -> tuple[int, dict[str, Any]]:
        """GET ``test-experiment/<id>/summary/``: ``(HTTP status, body)``.

        200 has the rows and 202 a ``poll`` URL. 400 and 503 are returned, not
        raised, because their body says what to do (no .cellpy file, a bad
        column, a read to try again); other errors raise as in `request`.
        """
        url = self.url_for(api_path(f"test-experiment/{test}/summary"))
        kwargs: dict[str, Any] = {"params": params or None, "timeout": self.timeout}
        response = self._send("GET", url, {}, kwargs)
        if response.status_code == 401 and self.refresh_auth():
            response = self._send("GET", url, {}, kwargs)
        if response.status_code not in (400, 503):
            self.raise_for_status(response, "GET", url)
        try:
            body = response.json()
        except ValueError as exc:
            # A 503 page from a proxy, for example: report the status.
            self.raise_for_status(response, "GET", url)
            raise ConnectorError(f"Non-JSON response from {response.url}") from exc
        if not isinstance(body, dict):
            raise ConnectorError(f"Unexpected response from {response.url}")
        return response.status_code, body

    def get_all(self, endpoint: str, **params: Any) -> list[Any]:
        """GET every row of a list endpoint, following DRF pagination."""
        return list(self.iter_rows(endpoint, **params))

    def iter_rows(self, endpoint: str, **params: Any) -> Iterator[Any]:
        """Yield rows of a list endpoint page by page."""
        payload = self.get(endpoint, **params)
        while True:
            if isinstance(payload, list):
                yield from payload
                return
            if not isinstance(payload, dict) or "results" not in payload:
                yield payload
                return
            yield from payload["results"]
            next_url = payload.get("next")
            if not next_url:
                return
            # ``next`` is absolute and already carries the query string.
            path = next_url.split(self.base_url, 1)[-1] if next_url.startswith(self.base_url) else next_url
            response = self.request("GET", path)
            payload = response.json()

    def whoami(self) -> dict[str, Any]:
        """Token + connection check: GET ``api/`` and report what worked."""
        response = self.check_connection()
        return {
            "url": self.base_url,
            "status": response.status_code,
            "authenticated": not self.anonymous,
            "scope": None if self.anonymous else self.scope,
        }
