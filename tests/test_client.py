"""Offline tests for ApiClientBase error mapping and retry policy."""

from __future__ import annotations

import pytest
import requests

from cellpy_connectors.client import ApiClientBase
from cellpy_connectors.errors import ConnectorAuthError, ConnectorError


class _FakeSession:
    def __init__(
        self,
        response: requests.Response | None = None,
        exc: Exception | None = None,
    ) -> None:
        self.response = response
        self.exc = exc
        self.calls: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **_kwargs: object) -> requests.Response:
        self.calls.append((method, url))
        if self.exc is not None:
            raise self.exc
        assert self.response is not None
        return self.response


def _response(status: int, text: str = "", url: str = "https://example.test/health") -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = url
    response._content = text.encode()
    return response


def test_session_retries_idempotent_methods_only() -> None:
    client = ApiClientBase("https://example.test")
    retry = client.session.get_adapter("https://").max_retries
    assert retry.total == 3
    for status in (429, 500, 502, 503, 504):
        assert status in retry.status_forcelist
    assert set(retry.allowed_methods) == {"GET", "HEAD", "OPTIONS"}
    assert "POST" not in retry.allowed_methods


def test_401_is_auth_error() -> None:
    session = _FakeSession(_response(401, "nope"))
    client = ApiClientBase("https://example.test", session=session)
    with pytest.raises(ConnectorAuthError, match="401") as caught:
        client.check_connection()
    assert "nope" in str(caught.value)
    assert session.calls == [("GET", "https://example.test/")]


def test_500_is_connector_error() -> None:
    session = _FakeSession(_response(500))
    client = ApiClientBase("https://example.test/api", session=session)
    with pytest.raises(ConnectorError, match="500") as caught:
        client.request("GET", "items")
    assert not isinstance(caught.value, ConnectorAuthError)
    assert session.calls == [("GET", "https://example.test/api/items")]


def test_network_error_is_connector_error() -> None:
    session = _FakeSession(exc=requests.ConnectionError("down"))
    client = ApiClientBase("https://example.test", session=session)
    with pytest.raises(ConnectorError, match="down"):
        client.request("GET", "health")


def test_check_connection_returns_ok() -> None:
    session = _FakeSession(_response(200, "ok"))
    client = ApiClientBase("https://example.test", session=session)
    client.health_path = "ready"
    response = client.check_connection()
    assert response.status_code == 200
    assert session.calls == [("GET", "https://example.test/ready")]


# -- hooks for token-based connectors (#49) ----------------------------------


class _Sequence:
    """Session double that answers with ``responses`` in order and keeps headers."""

    def __init__(self, *responses: requests.Response) -> None:
        self.responses = list(responses)
        self.headers: list[dict[str, str]] = []

    def request(self, method: str, url: str, **kwargs: object) -> requests.Response:
        headers = kwargs.get("headers") or {}
        assert isinstance(headers, dict)
        self.headers.append(dict(headers))
        return self.responses.pop(0)


class _TokenClient(ApiClientBase):
    """A minimal token connector: what a new connector writes instead of copying BatBase."""

    def __init__(self, session: _Sequence, *, can_refresh: bool = True) -> None:
        super().__init__("https://example.test/api", session=session)
        self.token = "t1"
        self.can_refresh = can_refresh

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def refresh_auth(self) -> bool:
        if not self.can_refresh:
            return False
        self.token = "t2"
        return True


def test_auth_headers_are_merged_into_every_request() -> None:
    session = _Sequence(_response(200))
    _TokenClient(session).request("GET", "items", headers={"Accept": "application/json"})
    assert session.headers == [{"Accept": "application/json", "Authorization": "Bearer t1"}]


def test_401_refreshes_once_then_retries_with_new_headers() -> None:
    session = _Sequence(_response(401), _response(200))
    response = _TokenClient(session).request("GET", "items")
    assert response.status_code == 200
    assert [h["Authorization"] for h in session.headers] == ["Bearer t1", "Bearer t2"]


def test_401_after_refresh_raises_without_looping() -> None:
    session = _Sequence(_response(401), _response(401))
    with pytest.raises(ConnectorAuthError) as caught:
        _TokenClient(session).request("GET", "items")
    assert caught.value.status_code == 401
    assert len(session.headers) == 2


def test_no_retry_when_refresh_declines() -> None:
    session = _Sequence(_response(401))
    with pytest.raises(ConnectorAuthError):
        _TokenClient(session, can_refresh=False).request("GET", "items")
    assert len(session.headers) == 1


def test_errors_carry_the_http_status() -> None:
    for status in (403, 404, 500):
        session = _FakeSession(_response(status))
        with pytest.raises(ConnectorError) as caught:
            ApiClientBase("https://example.test", session=session).request("GET", "x")
        assert caught.value.status_code == status


def test_network_error_has_no_status() -> None:
    session = _FakeSession(exc=requests.ConnectionError("down"))
    with pytest.raises(ConnectorError) as caught:
        ApiClientBase("https://example.test", session=session).request("GET", "x")
    assert caught.value.status_code is None


@pytest.mark.parametrize(
    "path",
    ["https://elsewhere.test/api/items", "http://example.test/api/items", "../other"],
)
def test_requests_never_leave_base_url(path: str) -> None:
    session = _Sequence(_response(200))
    with pytest.raises(ConnectorError, match="outside"):
        _TokenClient(session).request("GET", path)
    assert session.headers == []  # nothing was sent, so no token left the host


def test_absolute_url_under_base_url_is_allowed() -> None:
    session = _Sequence(_response(200))
    _TokenClient(session).request("GET", "https://example.test/api/items/?page=2")
    assert len(session.headers) == 1


def test_protocol_relative_path_stays_on_the_host() -> None:
    session = _FakeSession(_response(200))
    ApiClientBase("https://example.test/api", session=session).request("GET", "//elsewhere.test/x")
    assert session.calls == [("GET", "https://example.test/api/elsewhere.test/x")]
