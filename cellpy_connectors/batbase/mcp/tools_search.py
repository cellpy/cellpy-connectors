"""BatBase MCP tools: server-side search across one entity type."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import READ_ONLY, entity_id, list_page, run_tool

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_search_tool(server: MCPServer) -> None:
    """Register ``bb_search``, in this order."""
    _add_bb_search(server)


def _add_bb_search(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_search(
        ctx: Context,
        q: str,
        entity: str = "cell",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Server-side search across one allowed entity."""

        routes = {
            "cell": "cell",
            "project": "project",
            "test": "test-experiment",
            "protocol": "test-protocol",
            "slurry": "slurry",
        }

        def call(client: BatBaseClient) -> dict[str, Any]:
            route = routes.get(entity)
            if route is None:
                return {"error": f"entity must be one of {sorted(routes)}", "q": q}
            items, meta = list_page(client, route, page=page, page_size=page_size, search=q)
            return {
                "entity": entity,
                "q": q,
                "items": [
                    {
                        "id": entity_id(i),
                        "label": (i.get("name") or i.get("project_name") or i.get("label") or i.get("code")),
                    }
                    for i in items
                ],
                **meta,
            }

        return run_tool("bb_search", ctx, {"q": q, "entity": entity, "page": page}, call)
