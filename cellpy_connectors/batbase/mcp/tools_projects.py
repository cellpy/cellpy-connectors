"""BatBase MCP tools: projects and cells: who am I, list projects, find and get cells."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import (
    DATA_TAG,
    READ_ONLY,
    entity_id,
    list_page,
    project_ref,
    project_summary,
    run_tool,
)

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_project_tools(server: MCPServer) -> None:
    """Register ``bb_whoami``, ``bb_list_projects``, ``bb_find_cells``, ``bb_get_cell``, in this order."""
    _add_bb_whoami(server)
    _add_bb_list_projects(server)
    _add_bb_find_cells(server)
    _add_bb_get_cell(server)


def _add_bb_whoami(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_whoami(ctx: Context) -> dict[str, Any]:
        """Confirm the Bearer / credentials work; return host + project membership summary."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            base = client.whoami()
            projects, meta = list_page(client, "project", page=1, page_size=20)
            return {
                **base,
                "projects": [project_summary(p) for p in projects],
                "project_count": meta.get("count"),
                "note": ("Scopes and membership are enforced by BatBase /api/, not by MCP hints."),
            }

        return run_tool("bb_whoami", ctx, {}, call)


def _add_bb_list_projects(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_projects(
        ctx: Context,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """List projects the token user may see."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if search:
                filters["search"] = search
            items, meta = list_page(client, "project", page=page, page_size=page_size, **filters)
            return {
                "items": [project_summary(p) for p in items],
                **meta,
            }

        return run_tool("bb_list_projects", ctx, {"search": search, "page": page}, call)


def _add_bb_find_cells(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_find_cells(
        ctx: Context,
        q: str | None = None,
        project: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Find cells by search / project (page_size capped at 50)."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if q:
                filters["search"] = q
            if project is not None:
                filters["project"] = project
            items, meta = list_page(client, "cell", page=page, page_size=page_size, **filters)
            return {
                "items": [
                    {
                        "id": entity_id(c),
                        "name": c.get("name") or c.get("serial_number"),
                        "project": project_ref(c),
                    }
                    for c in items
                ],
                **meta,
            }

        return run_tool("bb_find_cells", ctx, {"q": q, "project": project, "page": page}, call)


def _add_bb_get_cell(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_cell(ctx: Context, id: int) -> dict[str, Any]:
        """Cell metadata by id (404 from BatBase if outside membership)."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            row = client.get(f"cell/{id}")
            return {
                "id": entity_id(row),
                "name": row.get("name") or row.get("serial_number"),
                "project": project_ref(row),
                "cell_type": row.get("cell_type"),
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_get_cell", ctx, {"id": id}, call)
