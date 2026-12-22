"""Offline tests for BatBase User MCP v0."""

from __future__ import annotations

import json
from typing import Any

import pytest

from cellpy_connectors.batbase import BatBaseClient
from cellpy_connectors.batbase.mcp import session as session_mod
from cellpy_connectors.batbase.mcp.session import (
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
    assert resolve_bearer(None) == "env-tok"


@pytest.mark.parametrize("headers", [{}, {"host": "x"}, {"authorization": "Bearer "}, {"authorization": "Basic a"}])
def test_http_caller_without_a_token_does_not_act_as_the_server(monkeypatch, headers):
    monkeypatch.setenv("BATBASE_MCP_TOKEN", "env-tok")
    monkeypatch.setenv("CELLPY_BATBASE_CLIENT_ID", "id")
    monkeypatch.setenv("CELLPY_BATBASE_CLIENT_SECRET", "secret")
    with pytest.raises(McpAuthError, match="your own token"):
        client_for(headers)
    monkeypatch.setenv("BATBASE_MCP_SHARE_CREDENTIALS", "1")
    assert resolve_bearer(headers) == "env-tok"


def test_clamp_page_size():
    assert clamp_page_size(None) == 20
    assert clamp_page_size(3) == 3
    assert clamp_page_size(999) == PAGE_SIZE_MAX
    assert clamp_page_size(0) == 1


def test_rate_limit_trips(monkeypatch):
    monkeypatch.setattr(session_mod, "_LIMITER", session_mod.RateLimiter(limit=2))
    check_rate_limit("tok")
    check_rate_limit("tok")
    with pytest.raises(McpAuthError):
        check_rate_limit("tok")


def test_client_for_uses_access_token(monkeypatch):
    monkeypatch.setattr(session_mod, "_LIMITER", session_mod.RateLimiter())
    client = client_for({"Authorization": "Bearer static-1"}, base_url="http://example.test")
    assert isinstance(client, BatBaseClient)
    assert client._static_token == "static-1"


def test_tools_registered_and_whoami_read_only():
    pytest.importorskip("mcp")
    import asyncio

    from cellpy_connectors.batbase.mcp.server import build_server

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
    from cellpy_connectors.batbase.mcp import common as common_mod

    fake = _FakeSession(
        {
            "api/project": {
                "count": 1,
                "next": None,
                # BatBase ProjectSerializer uses pk + project_name (not id/name).
                "results": [{"pk": 7, "project_name": "SAL"}],
            }
        }
    )
    client = BatBaseClient("http://example.test", anonymous=True, session=fake)
    items, meta = common_mod._page(client.get("project"))
    assert common_mod.entity_id(items[0]) == 7
    assert common_mod.project_summary(items[0]) == {"id": 7, "name": "SAL"}
    assert meta["count"] == 1


def test_list_page_honors_page_size_without_skipping_rows():
    """Logical page_size remaps onto BatBase's fixed API pages (size 10)."""
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import common as common_mod

    rows = [{"id": i, "name": f"c{i}", "project": 10} for i in range(1, 26)]

    class _Client:
        def get(self, endpoint: str, **params: Any):
            assert endpoint == "cell"
            page = int(params.get("page", 1))
            start = (page - 1) * common_mod.BATBASE_API_PAGE_SIZE
            chunk = rows[start : start + common_mod.BATBASE_API_PAGE_SIZE]
            nxt = (
                f"http://example.test/api/cell/?page={page + 1}"
                if start + common_mod.BATBASE_API_PAGE_SIZE < len(rows)
                else None
            )
            return {"count": len(rows), "next": nxt, "results": chunk}

    client = _Client()
    page1, meta1 = common_mod.list_page(client, "cell", page=1, page_size=5)
    assert [c["id"] for c in page1] == [1, 2, 3, 4, 5]
    assert meta1["next"] is True
    assert meta1["count"] == 25

    page2, meta2 = common_mod.list_page(client, "cell", page=2, page_size=5)
    assert [c["id"] for c in page2] == [6, 7, 8, 9, 10]
    assert meta2["next"] is True

    page3, _ = common_mod.list_page(client, "cell", page=3, page_size=5)
    assert [c["id"] for c in page3] == [11, 12, 13, 14, 15]

    wide, meta_wide = common_mod.list_page(client, "cell", page=1, page_size=20)
    assert [c["id"] for c in wide] == list(range(1, 21))
    assert meta_wide["next"] is True

    last, meta_last = common_mod.list_page(client, "cell", page=5, page_size=5)
    assert [c["id"] for c in last] == [21, 22, 23, 24, 25]
    assert meta_last["next"] is False


def test_list_page_past_end_returns_empty_not_error():
    """BatBase 404s invalid pages; MCP should return [] / next=false."""
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import common as common_mod
    from cellpy_connectors.errors import ConnectorError

    rows = [{"id": i} for i in range(1, 11)]

    class _Client:
        def get(self, endpoint: str, **params: Any):
            page = int(params.get("page", 1))
            if page > 1:
                raise ConnectorError("Invalid page.", status_code=404)
            return {
                "count": len(rows),
                "next": None,
                "results": rows,
            }

    # page=3, page_size=5 → BatBase API page 2 → past-end 404 → empty.
    items, meta = common_mod.list_page(_Client(), "cell", page=3, page_size=5)
    assert items == []
    assert meta["next"] is False

    # Mid-fetch: page_size needs a second API page that 404s — keep what we have.
    class _Partial:
        def get(self, endpoint: str, **params: Any):
            page = int(params.get("page", 1))
            if page == 1:
                return {
                    "count": 10,
                    "next": "http://example.test/api/cell/?page=2",
                    "results": rows,
                }
            raise ConnectorError("Invalid page.", status_code=404)

    wide, meta_wide = common_mod.list_page(_Partial(), "cell", page=1, page_size=20)
    assert [c["id"] for c in wide] == list(range(1, 11))
    assert meta_wide["next"] is False


def test_list_page_api_page_one_404_still_raises():
    """Logical page>1 can still hit BatBase page 1; a real 404 must surface."""
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import common as common_mod
    from cellpy_connectors.errors import ConnectorError

    class _Boom:
        def get(self, endpoint: str, **params: Any):
            assert int(params.get("page", 1)) == 1
            raise ConnectorError("No Cell matches the given query.", status_code=404)

    with pytest.raises(ConnectorError) as exc:
        # page=2, page_size=5 → start=5 → still BatBase API page 1 with skip.
        common_mod.list_page(_Boom(), "cell", page=2, page_size=5)
    assert exc.value.status_code == 404


def test_project_ref_keeps_null_and_reads_assigned():
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import common as common_mod

    assert common_mod.project_ref({"id": 1, "project": None}) is None
    assert common_mod.project_ref({"id": 2, "project": 10}) == 10
    assert common_mod.project_ref({"id": 3, "project": {"pk": 10}}) == 10
    assert common_mod.project_ref({"id": 4, "project_id": 12}) == 12


def test_run_raises_tool_error_with_is_error_path(monkeypatch):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver.exceptions import ToolError

    from cellpy_connectors.batbase.mcp import common as common_mod
    from cellpy_connectors.errors import ConnectorError

    class _Boom:
        pass

    def fake_client_for(_headers=None, **_kwargs):
        return _Boom()

    monkeypatch.setattr(common_mod, "client_for", fake_client_for)
    monkeypatch.setattr(common_mod, "audit", lambda *a, **k: None)

    def boom(_client):
        raise ConnectorError("BatBase refused GET http://x/api/cell/9/ (404): Not found.")

    with pytest.raises(ToolError) as exc:
        common_mod.run_tool("bb_get_cell", None, {"id": 9}, boom)
    assert "404" in str(exc.value)
    assert "Not found" in str(exc.value)


def test_public_error_message_is_capped():
    pytest.importorskip("mcp")
    from cellpy_connectors.batbase.mcp import common as common_mod

    long = "x" * (common_mod._ERROR_MESSAGE_MAX + 50)
    out = common_mod._public_error_message(RuntimeError(long))
    assert len(out) <= common_mod._ERROR_MESSAGE_MAX + 1
    assert out.endswith("…")


def test_package_sources_do_not_import_cellpy():
    import inspect

    from cellpy_connectors.batbase.mcp import server, session, tools

    for mod in (session, server, tools):
        src = inspect.getsource(mod)
        assert "import cellpy\n" not in src
        assert "from cellpy " not in src
        assert "from cellpy." not in src


def test_cli_help_exits_zero():
    from cellpy_connectors.batbase.mcp.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
