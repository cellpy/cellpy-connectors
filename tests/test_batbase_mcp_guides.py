"""BatBase MCP: lookup, whoami via /api/me/, guides, resources and skills (#112).

Offline: a fake client answers ``get`` (JSON endpoints) and ``get_text``
(``/llms.txt`` and ``/help/<slug>.md``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from typing import Any

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError

from cellpy_connectors.batbase.mcp import common, guides, skills
from cellpy_connectors.batbase.mcp.server import build_server
from cellpy_connectors.errors import ConnectorError

LLMS_TXT = """# BatBase

> Battery cell records for IFE.

## Guides

- [Set up cellpy](http://bb.test/help/cellpy-setup.md): Point cellpy at BatBase and fetch test data.
- [Find cells and tests](http://bb.test/help/find-cells-and-tests.md): Filters, lookup and campaigns.
- [Drafts, flags and statuses](http://bb.test/help/drafts-flags-statuses.md)

## API

- [OpenAPI schema](http://bb.test/api/schema/): every endpoint.
"""

GUIDE_MD = "# Set up cellpy\n\n> Point cellpy at BatBase.\n\nRun `cellpy setup`."


class FakeClient:
    base_url = "http://bb.test"

    def __init__(self, routes: dict[str, Any] | None = None, texts: dict[str, str] | None = None):
        self.routes = routes or {}
        self.texts = {"llms.txt": LLMS_TXT, "help/cellpy-setup.md": GUIDE_MD} if texts is None else texts
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.text_calls: list[str] = []

    def get(self, endpoint: str, **params: Any) -> Any:
        self.calls.append((endpoint, params))
        if endpoint not in self.routes:
            raise ConnectorError(f"HTTP 404 from {endpoint}", status_code=404)
        return self.routes[endpoint]

    def get_text(self, path: str) -> str:
        self.text_calls.append(path)
        if path not in self.texts:
            raise ConnectorError(f"HTTP 404 from {path}", status_code=404)
        return self.texts[path]

    def whoami(self) -> dict[str, Any]:
        return {"base_url": self.base_url, "authenticated": True}


@pytest.fixture(autouse=True)
def _fresh_guide_cache() -> Iterator[None]:
    guides.clear_cache()
    yield
    guides.clear_cache()


@pytest.fixture
def use(monkeypatch) -> Callable[[FakeClient], FakeClient]:
    """Make every tool, resource and skill handler use ``client``."""

    def install(client: FakeClient) -> FakeClient:
        monkeypatch.setattr(common, "client_for", lambda headers=None, **kw: client)
        monkeypatch.setattr(skills, "client_for", lambda headers=None, **kw: client)
        return client

    return install


def call_tool(tool: str, /, **arguments: Any) -> Any:
    return build_server()._tool_manager.get_tool(tool).fn(None, **arguments)


# --- llms.txt parsing and ranking -------------------------------------------------


def test_parse_llms_txt_reads_only_the_guides_section():
    found = guides.parse_llms_txt(LLMS_TXT)
    assert [g.slug for g in found] == ["cellpy-setup", "find-cells-and-tests", "drafts-flags-statuses"]
    assert found[0].title == "Set up cellpy"
    assert found[0].summary == "Point cellpy at BatBase and fetch test data."
    assert found[0].url == "http://bb.test/help/cellpy-setup.md"
    assert found[2].summary == ""


def test_search_guides_ranks_title_words_first():
    found = guides.parse_llms_txt(LLMS_TXT)
    assert [g.slug for g in guides.search_guides(found, "cellpy")] == ["cellpy-setup"]
    assert [g.slug for g in guides.search_guides(found, "")] == [g.slug for g in found]
    assert guides.search_guides(found, "", limit=1) == found[:1]
    assert guides.search_guides(found, "nothing-like-this") == []


def test_guide_index_is_cached_per_host():
    client = FakeClient()
    guides.guide_index(client)
    guides.guide_index(client)
    assert client.text_calls == ["llms.txt"]


# --- tools --------------------------------------------------------------------------


def test_search_guides_tool(use):
    use(FakeClient())
    answer = call_tool("bb_search_guides", q="set up cellpy")
    assert answer["query"] == "set up cellpy"
    assert answer["guides"][0] == {
        "slug": "cellpy-setup",
        "title": "Set up cellpy",
        "summary": "Point cellpy at BatBase and fetch test data.",
        "url": "http://bb.test/help/cellpy-setup.md",
    }


def test_search_guides_on_old_batbase_says_upgrade(use):
    use(FakeClient(texts={}))
    with pytest.raises(ToolError, match=r"no /llms\.txt"):
        call_tool("bb_search_guides")


def test_get_guide_tool_and_unknown_slug(use):
    client = use(FakeClient())
    assert call_tool("bb_get_guide", slug="cellpy-setup") == {"slug": "cellpy-setup", "markdown": GUIDE_MD}
    with pytest.raises(ToolError, match="No guide 'nope'"):
        call_tool("bb_get_guide", slug="nope")
    with pytest.raises(ToolError, match="Not a guide name"):
        call_tool("bb_get_guide", slug="../api/me")
    assert "help/../api/me.md" not in client.text_calls


def test_lookup_maps_rows(use):
    row = {"model": "cell", "id": 5, "kind": "Cell", "text": "SAL-001", "how": "exact", "url": "/c/5/", "api_url": None}
    client = use(FakeClient({"lookup": {"q": "sal-001", "results": [row]}}))
    answer = call_tool("bb_lookup", q="sal-001")
    assert answer["results"] == [row]
    assert client.calls == [("lookup", {"q": "sal-001"})]


def test_lookup_on_old_batbase_points_to_search(use):
    use(FakeClient())
    with pytest.raises(ToolError, match="use bb_search"):
        call_tool("bb_lookup", q="x")


def test_find_cells_sends_new_filters(use):
    client = use(FakeClient({"cell": {"count": 0, "next": None, "results": []}}))
    call_tool("bb_find_cells", status="bol", cell_type=3, campaign="spring")
    assert client.calls[0] == ("cell", {"page": 1, "status": "bol", "cell_type": 3, "campaign": "spring"})


def test_whoami_uses_api_me(use):
    me = {
        "username": "kari",
        "scopes": ["read"],
        "is_superuser": False,
        "batbase_version": "2.1.0",
        "projects": [{"id": 7, "code": "SAL", "name": "Salt"}],
    }
    client = use(FakeClient({"me": me}))
    answer = call_tool("bb_whoami")
    assert answer["username"] == "kari" and answer["scopes"] == ["read"]
    assert answer["projects"] == me["projects"] and answer["project_count"] == 1
    assert [c[0] for c in client.calls] == ["me"]


def test_whoami_falls_back_to_project_list(use):
    client = use(FakeClient({"project": {"count": 1, "next": None, "results": [{"pk": 7, "project_name": "SAL"}]}}))
    answer = call_tool("bb_whoami")
    assert answer["projects"] == [{"id": 7, "name": "SAL"}]
    assert [c[0] for c in client.calls] == ["me", "project"]


# --- resources and skills ------------------------------------------------------------


def _read(server: Any, uri: str) -> str:
    contents = asyncio.run(server.read_resource(uri))
    return next(iter(contents)).content


def test_resources_serve_llms_txt_guides_and_skill_md(use):
    use(FakeClient())
    server = build_server()
    assert _read(server, "batbase://llms.txt") == LLMS_TXT
    assert _read(server, "batbase://guides/cellpy-setup") == GUIDE_MD
    skill_md = _read(server, "skill://batbase-cellpy-setup/SKILL.md")
    assert skill_md.startswith(
        '---\nname: batbase-cellpy-setup\ndescription: "Point cellpy at BatBase and fetch test data."\n---\n\n'
    )
    assert skill_md.endswith(GUIDE_MD)


def test_skills_list_and_get(use):
    use(FakeClient())
    ext = skills.GuidesSkillsExtension()
    listed = asyncio.run(ext._list(None, None))  # type: ignore[arg-type]
    assert listed["resultType"] == "complete" and listed["cacheScope"] == "private"
    first = listed["skills"][0]
    assert first == {
        "uri": "skill://batbase-cellpy-setup/SKILL.md",
        "frontmatter": {"name": "batbase-cellpy-setup", "description": "Point cellpy at BatBase and fetch test data."},
        "resources": "dynamic",
    }
    # A guide without a summary uses its title as the description.
    assert listed["skills"][2]["frontmatter"]["description"] == "Drafts, flags and statuses"

    got = asyncio.run(ext._get(None, skills.SkillGetParams(uri=first["uri"])))  # type: ignore[arg-type]
    assert got["skill"] == first
    with pytest.raises(guides.GuideNotFound):
        asyncio.run(ext._get(None, skills.SkillGetParams(uri="skill://other/SKILL.md")))  # type: ignore[arg-type]
    with pytest.raises(guides.GuideNotFound):
        asyncio.run(ext._get(None, skills.SkillGetParams(uri="skill://batbase-nope/SKILL.md")))  # type: ignore[arg-type]


def test_server_advertises_instructions_and_skills_extension():
    server = build_server()
    assert "bb_lookup" in (server.instructions or "")
    assert skills.SKILLS_EXTENSION in {e.identifier for e in server._extensions}
