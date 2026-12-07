"""Offline tests for BatBase User MCP v0."""

from __future__ import annotations

import json
from typing import Any

import pytest

from cellpy_connectors.batbase import BatBaseClient
from cellpy_connectors.batbase.mcp import session as session_mod
from cellpy_connectors.batbase_mcp.session import (
    PAGE_SIZE_MAX,
    McpAuthError,
    check_rate_limit,
    clamp_page_size,
    client_for,
    resolve_bearer,
)


class _Resp:
    def __init__(self, payload: Any, status: int = 200):
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload
        self.url = "http://example.test/api/"

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")



class _FakeSession:
    def __init__(self, routes: dict[str, Any]):
        self.routes = routes
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs: Any):
        self.calls.append((method, url, kwargs))
        path = url.split("://", 1)[-1]
        path = path.split("/", 1)[-1] if "/" in path else path
        # url like http://example.test/api/project/
        key = url.rstrip("/").split("example.test/", 1)[-1]
        for prefix, payload in self.routes.items():
            if key.startswith(prefix.rstrip("/")):
                return _Resp(payload)
        return _Resp({"detail": "missing"}, status=404)


def test_resolve_bearer_from_headers_and_env(monkeypatch):
    assert resolve_bearer({"authorization": "Bearer abc"}) == "abc"
    monkeypatch.setenv("BATBASE_MCP_TOKEN", "env-tok")
    assert resolve_bearer({}) == "env-tok"
    assert resolve_bearer(None) == "env-tok"


def test_clamp_page_size():
    assert clamp_page_size(None) == 20
    assert clamp_page_size(3) == 3
    assert clamp_page_size(999) == PAGE_SIZE_MAX
    assert clamp_page_size(0) == 1


def test_rate_limit_trips(monkeypatch):
    session_mod._RATE.clear()
    monkeypatch.setattr(session_mod, "RATE_LIMIT_PER_MINUTE", 2)
    check_rate_limit("tok")
    check_rate_limit("tok")
    with pytest.raises(McpAuthError):
        check_rate_limit("tok")


def test_client_for_uses_access_token(monkeypatch):
    session_mod._RATE.clear()
    client = client_for({"Authorization": "Bearer static-1"}, base_url="http://example.test")
    assert isinstance(client, BatBaseClient)
    assert client._static_token == "static-1"


def test_tools_registered_and_whoami_read_only():
    pytest.importorskip("mcp")
    import asyncio

    from cellpy_connectors.batbase_mcp.server import build_server

    server = build_server()
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names >= {
        "bb_whoami",
        "bb_cellpy_status",
        "bb_summary_preview",
        "bb_search",
    }
    whoami = next(t for t in tools if t.name == "bb_whoami")
    assert whoami.annotations is not None
    assert whoami.annotations.read_only_hint is True
    assert whoami.annotations.destructive_hint is False


def test_bb_list_projects_via_fake_client():
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import tools as tools_mod

    fake = _FakeSession(
        {
            "api/project": {
                "count": 1,
                "next": None,
                "results": [{"id": 7, "project_name": "SAL"}],
            }
        }
    )
    client = BatBaseClient("http://example.test", anonymous=True, session=fake)
    items, meta = tools_mod._page(client.get("project"))
    assert items[0]["id"] == 7
    assert meta["count"] == 1


def test_package_sources_do_not_import_cellpy():
    import inspect

    from cellpy_connectors.batbase.mcp import server, session, tools

    for mod in (session, server, tools):
        src = inspect.getsource(mod)
        assert "import cellpy\n" not in src
        assert "from cellpy " not in src
        assert "from cellpy." not in src


def test_cli_help_exits_zero():
    from cellpy_connectors.batbase_mcp.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
