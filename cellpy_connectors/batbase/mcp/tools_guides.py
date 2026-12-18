"""BatBase MCP tools: how-to guides (#112).

``bb_search_guides`` ranks BatBase's guides (from its ``/llms.txt``) for a
question; ``bb_get_guide`` returns one guide's Markdown. The same guides are
also resources and skills (`cellpy_connectors.batbase.mcp.skills`), for
clients that load those.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypedDict

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import READ_ONLY, run_tool
from cellpy_connectors.batbase.mcp.guides import get_guide_text, guide_index, search_guides

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


class GuideSummary(TypedDict):
    slug: str
    title: str
    summary: str
    url: str


class GuideSearchResult(TypedDict):
    query: str
    guides: list[GuideSummary]


class GuideText(TypedDict):
    slug: str
    markdown: str


def register_guide_tools(server: MCPServer) -> None:
    """Register ``bb_search_guides``, ``bb_get_guide``, in this order."""
    _add_bb_search_guides(server)
    _add_bb_get_guide(server)


def _add_bb_search_guides(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_search_guides(ctx: Context, q: str = "", limit: int = 5) -> GuideSearchResult:
        """Find BatBase how-to guides for a question (e.g. "set up cellpy", "drafts").

        Empty ``q`` lists every guide. Read one with bb_get_guide(slug).
        """

        def call(client: BatBaseClient) -> GuideSearchResult:
            found = search_guides(guide_index(client), q, limit=max(1, min(int(limit), 20)))
            return {
                "query": q,
                "guides": [
                    {"slug": g.slug, "title": g.title, "summary": g.summary, "url": g.url} for g in found
                ],
            }

        return run_tool("bb_search_guides", ctx, {"q": q}, call)


def _add_bb_get_guide(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_guide(ctx: Context, slug: str) -> GuideText:
        """One BatBase how-to guide as Markdown, with this BatBase's own addresses filled in."""

        def call(client: BatBaseClient) -> GuideText:
            return {"slug": slug, "markdown": get_guide_text(client, slug)}

        return run_tool("bb_get_guide", ctx, {"slug": slug}, call)
