"""Error and edge paths of the BatBase client, reading names, readings and the MCP package (#104).

Each test reaches lines no other test did; messages are asserted word for word.
"""

from __future__ import annotations

from typing import Any

import pytest
import requests

from cellpy_connectors.batbase.reading_names import ReadingNames, load_reading_names_arg, rules_for_test
from cellpy_connectors.errors import ConnectorError, ProcessingError
from cellpy_connectors.processing import readings
from cellpy_connectors.processing.reading_rules import ReadingNamesError, ReadingRule
from tests.test_batbase import (  # noqa: F401
    BASE,
    TOKEN_URL,
    _client,
    _json_response,
    _ScriptedSession,
    _token_response,
    no_env,
)

# -- the BatBase client ---------------------------------------------------------------


class _Failing:
    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        raise requests.ConnectionError("connection refused")


def _text_response(status: int, text: str, url: str) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.url = url
    response._content = text.encode()
    return response


@pytest.mark.usefixtures("no_env")
def test_a_token_request_that_fails_in_transit() -> None:
    with pytest.raises(ConnectorError, match=f"^Token request to {TOKEN_URL} failed: connection refused$"):
        _client(_Failing()).get("cell")


@pytest.mark.usefixtures("no_env")
@pytest.mark.parametrize("body", ["not json", '{"expires_in": 10}', '{"access_token": "t", "expires_in": "soon"}'])
def test_an_unexpected_token_response(body: str) -> None:
    session = _ScriptedSession(_text_response(200, body, TOKEN_URL))
    with pytest.raises(ConnectorError, match=f"^Unexpected token response from {TOKEN_URL}: "):
        _client(session).get("cell")


@pytest.mark.usefixtures("no_env")
def test_a_post_answered_with_non_json() -> None:
    url = f"{BASE}/api/test-observation/bulk/"
    session = _ScriptedSession(_token_response(), _text_response(201, "created", url))
    with pytest.raises(ConnectorError, match=f"^Non-JSON response from {url}$"):
        _client(session).post("test-observation/bulk", {"readings": []})


@pytest.mark.usefixtures("no_env")
def test_iter_rows_follows_next_links() -> None:
    session = _ScriptedSession(
        _token_response(),
        _json_response(200, {"results": [1, 2], "next": f"{BASE}/api/cell/?page=2"}),
        _json_response(200, {"results": [3], "next": None}),
    )
    assert _client(session).get_all("cell") == [1, 2, 3]
    assert [call.url for call in session.api_calls] == [f"{BASE}/api/cell/", f"{BASE}/api/cell/?page=2"]


@pytest.mark.usefixtures("no_env")
def test_whoami_reports_the_connection() -> None:
    session = _ScriptedSession(_token_response(), _json_response(200, {"cells": f"{BASE}/api/cell/"}))
    assert _client(session).whoami() == {"url": f"{BASE}/", "status": 200, "authenticated": True, "scope": "read"}
    anonymous = _ScriptedSession(_json_response(200, {}))
    assert _client(anonymous, anonymous=True).whoami() == {"url": f"{BASE}/", "status": 200, "authenticated": False, "scope": None}


# -- reading names ---------------------------------------------------------------------


RULE = ReadingRule(reading="capacity", name="capacity_c4", rate="c4")


def test_single_test_rules() -> None:
    assert ReadingNames(names=("capacity_c4",)).single_test_rules() is None
    assert ReadingNames(by_test={5: (RULE,)}).single_test_rules() == (RULE,)
    assert ReadingNames(by_test={0: (RULE,), 5: ()}).single_test_rules() == (RULE,)
    assert ReadingNames(by_test={4: (RULE,), 5: ()}).single_test_rules() is None


@pytest.mark.parametrize("text", ["rules/missing.json", "missing.json", "C:\\rules\\missing"])
def test_a_missing_rules_file_is_named(text: str) -> None:
    with pytest.raises(ReadingNamesError, match=r"^reading-names file not found: "):
        load_reading_names_arg(text)


def test_an_empty_name_list_is_refused() -> None:
    from cellpy_connectors.batbase.reading_names import parse_reading_name_list

    with pytest.raises(ReadingNamesError, match=r"^reading-names list is empty$"):
        parse_reading_name_list(" , ,")


def test_rules_for_test_without_reading_names() -> None:
    assert rules_for_test(None, 7) == (None, None)
    assert rules_for_test(ReadingNames(names=("capacity_c4",)), 7) == (None, ("capacity_c4",))


# -- readings ----------------------------------------------------------------------------


def test_a_reading_names_error_in_extract_is_a_processing_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(readings, "_import_checkup", lambda: lambda cell, **kwargs: [])
    extract = readings.bound_extract(rules=None, names=("not_rated",), options=None)
    with pytest.raises(ProcessingError, match=r"^Not a rated reading name: 'not_rated'$"):
        extract("cell")


def test_checkup_supports_is_false_without_checkup_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> Any:
        raise ReadingNamesError("no cellpy.utils.readings")

    monkeypatch.setattr(readings, "_import_checkup", missing)
    assert readings.checkup_supports(rates=True) is False


# -- the MCP package ------------------------------------------------------------------------


def test_the_package_builds_the_server_lazily() -> None:
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase import mcp as mcp_package
    from cellpy_connectors.batbase.mcp import server

    built = mcp_package.build_server()
    assert type(built) is type(server.build_server())
