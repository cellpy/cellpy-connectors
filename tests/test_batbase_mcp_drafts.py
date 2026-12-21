"""BatBase MCP draft tools (BatBase #1440, #1441): off by default, rows passed through.

Offline: a fake client answers ``post_drafts`` and ``get_text`` (the OpenAPI
schema); ``BatBaseClient.post_drafts`` is checked against a fake session.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
import requests

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError

from cellpy_connectors.batbase.client import BatBaseClient
from cellpy_connectors.batbase.mcp import common, session, tools_drafts
from cellpy_connectors.batbase.mcp.server import build_server
from cellpy_connectors.errors import ConnectorError

DRAFT_TOOLS = {"bb_draft_resources", "bb_preview_drafts", "bb_create_drafts"}

SCHEMA = {
    "paths": {
        "/api/cell/": {
            "post": {
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/CellRequest"}}}
                }
            }
        },
    },
    "components": {
        "schemas": {
            "ResourceEnum": {"type": "string", "enum": ["cell", "test-experiment"]},
            "DraftRowRequest": {"properties": {"resource": {"$ref": "#/components/schemas/ResourceEnum"}}},
            "StatusEnum": {"type": "string", "enum": ["bol", "eol", ""], "description": "* `bol` - BOL"},
            "CellRequest": {
                "type": "object",
                "required": ["origin"],
                "properties": {
                    "origin": {"type": "string", "description": "Where the cell comes from"},
                    "project": {"type": "integer", "nullable": True},
                    "status": {"allOf": [{"$ref": "#/components/schemas/StatusEnum"}]},
                    "uuid": {"type": "string", "readOnly": True},
                },
            },
        }
    },
}

ROWS = [{"resource": "cell", "ref": "c1", "data": {"origin": "commercial"}}]


class FakeClient:
    base_url = "http://bb.test"

    def __init__(self, answer: Any = None, error: Exception | None = None, schema: dict[str, Any] | None = None):
        self.answer = answer
        self.error = error
        self.schema = SCHEMA if schema is None else schema
        self.posts: list[tuple[list[Any], bool]] = []

    def post_drafts(self, rows: list[Any], *, preview: bool) -> Any:
        self.posts.append((rows, preview))
        if self.error is not None:
            raise self.error
        return self.answer

    def get_text(self, path: str) -> str:
        assert path == "api/schema/?format=json"
        return json.dumps(self.schema)


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    tools_drafts.clear_cache()
    yield
    tools_drafts.clear_cache()


@pytest.fixture
def call(monkeypatch) -> Callable[..., Any]:
    server = build_server(allow_drafts=True)

    def run(client: FakeClient, tool: str, /, **arguments: Any) -> Any:
        monkeypatch.setattr(common, "client_for", lambda headers=None, **kw: client)
        return server._tool_manager.get_tool(tool).fn(None, **arguments)

    return run


def _tool_names(server: Any) -> set[str]:
    return {t.name for t in asyncio.run(server.list_tools())}


# --- off by default -----------------------------------------------------------


def test_draft_tools_are_off_by_default(monkeypatch):
    monkeypatch.delenv("BATBASE_MCP_ALLOW_DRAFTS", raising=False)
    server = build_server()
    assert not (_tool_names(server) & DRAFT_TOOLS)
    assert "No tool writes, edits or deletes." in (server.instructions or "")
    assert session.client_scope() == "read"


def test_flag_turns_them_on_and_asks_for_the_draft_scope(monkeypatch):
    monkeypatch.setenv("BATBASE_MCP_ALLOW_DRAFTS", "1")
    server = build_server()
    assert _tool_names(server) >= DRAFT_TOOLS
    assert "bb_preview_drafts" in (server.instructions or "")
    assert session.client_scope() == "read draft"


def test_annotations():
    tools = {t.name: t for t in asyncio.run(build_server(allow_drafts=True).list_tools())}
    create = tools["bb_create_drafts"].annotations
    assert create is not None and create.read_only_hint is False and create.destructive_hint is False
    preview = tools["bb_preview_drafts"].annotations
    assert preview is not None and preview.read_only_hint is True


# --- resources from the OpenAPI schema ----------------------------------------


def test_resources_from_schema():
    resources = tools_drafts.resources_from_schema(SCHEMA)
    assert list(resources) == ["cell", "test-experiment"]
    fields = resources["cell"]["fields"]
    assert fields["origin"] == {"type": "string", "required": True, "description": "Where the cell comes from"}
    assert fields["project"] == {"type": "integer", "required": False, "nullable": True}
    assert fields["status"]["choices"] == ["bol", "eol"]
    assert "description" not in fields["status"]  # enum listings are dropped
    assert "uuid" not in fields
    assert resources["test-experiment"] == {"fields": {}}


def test_draft_resources_tool_and_old_batbase(call):
    answer = call(FakeClient(), "bb_draft_resources")
    assert "cell" in answer["resources"]
    tools_drafts.clear_cache()
    with pytest.raises(ToolError, match="no draft API"):
        call(FakeClient(schema={"paths": {}, "components": {"schemas": {}}}), "bb_draft_resources")


# --- preview and create -------------------------------------------------------


def test_preview_and_create_pass_rows_through(call):
    answer = {"created": False, "rows": [{"index": 0, "id": 5}]}
    client = FakeClient(answer=answer)
    assert call(client, "bb_preview_drafts", rows=ROWS) == {"ok": True, "created": False, "rows": answer["rows"]}
    client.answer = {"created": True, "rows": [{"index": 0, "id": 7, "url": "/cells/7/"}]}
    out = call(client, "bb_create_drafts", rows=ROWS)
    assert out["ok"] and out["created"] and out["rows"][0]["url"] == "/cells/7/"
    assert client.posts == [(ROWS, True), (ROWS, False)]


def test_row_error_is_returned_not_raised(call):
    error = {"index": 0, "detail": {"origin": ["This field is required."]}}
    out = call(FakeClient(answer={"created": False, "error": error}), "bb_create_drafts", rows=ROWS)
    assert out == {"ok": False, "created": False, "error": error}


def test_403_explains_the_scope(call):
    client = FakeClient(error=ConnectorError("refused", status_code=403))
    with pytest.raises(ToolError, match="'draft' scope"):
        call(client, "bb_create_drafts", rows=ROWS)


def test_empty_rows_refused(call):
    with pytest.raises(ToolError, match="non-empty list"):
        call(FakeClient(answer={}), "bb_preview_drafts", rows=[])


# --- BatBaseClient.post_drafts ------------------------------------------------


class _Session:
    def __init__(self, status: int, body: Any):
        self.status, self.body = status, body
        self.calls: list[tuple[str, str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        self.calls.append((method, url, kwargs.get("json")))
        response = requests.Response()
        response.status_code = self.status
        response.url = url
        response._content = json.dumps(self.body).encode()
        return response


@pytest.mark.parametrize("preview, path", [(True, "/api/drafts/preview/"), (False, "/api/drafts/")])
def test_client_posts_rows(preview, path):
    fake = _Session(201, {"created": True, "rows": []})
    client = BatBaseClient("http://example.test", access_token="t", session=fake)
    assert client.post_drafts(ROWS, preview=preview) == {"created": True, "rows": []}
    assert fake.calls == [("POST", f"http://example.test{path}", {"rows": ROWS})]


def test_client_returns_400_body_and_raises_on_403():
    error = {"created": False, "error": {"index": 0, "detail": {}}}
    client = BatBaseClient("http://example.test", access_token="t", session=_Session(400, error))
    assert client.post_drafts(ROWS, preview=False) == error
    client = BatBaseClient("http://example.test", access_token="t", session=_Session(403, {"detail": "no"}))
    with pytest.raises(ConnectorError) as info:
        client.post_drafts(ROWS, preview=False)
    assert info.value.status_code == 403
