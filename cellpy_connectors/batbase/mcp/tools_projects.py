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
from cellpy_connectors.errors import ConnectorError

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
        """Who the credentials act as: user, token scopes and the projects (id, code, name) they can read.

        Start here: project ids are the ``project`` filter of bb_find_cells and bb_list_tests.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            base = client.whoami()
            note = "Scopes and membership are enforced by BatBase /api/, not by MCP hints."
            try:
                me = client.get("me")
            except ConnectorError as exc:
                if exc.status_code != 404:
                    raise
                me = None  # BatBase before #1428: no /api/me/
            if isinstance(me, dict):
                projects = me.get("projects") or []
                return {
                    **base,
                    "username": me.get("username"),
                    "scopes": me.get("scopes"),
                    "is_superuser": me.get("is_superuser"),
                    "batbase_version": me.get("batbase_version"),
                    "projects": projects,
                    "project_count": len(projects),
                    "note": note,
                }
            projects, meta = list_page(client, "project", page=1, page_size=20)
            return {
                **base,
                "projects": [project_summary(p) for p in projects],
                "project_count": meta.get("count"),
                "note": note,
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
        status: str | None = None,
        cell_type: int | None = None,
        campaign: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Find cells by name/serial search, project id, status, cell type id or campaign code.

        ``status`` is one of unknown, bol, eol, second_life. Filters narrow what
        the user may see: a foreign project gives an empty list. page_size ≤ 50.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if q:
                filters["search"] = q
            if project is not None:
                filters["project"] = project
            if status:
                filters["status"] = status
            if cell_type is not None:
                filters["cell_type"] = cell_type
            if campaign:
                filters["campaign"] = campaign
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

        return run_tool(
            "bb_find_cells",
            ctx,
            {"q": q, "project": project, "status": status, "cell_type": cell_type, "campaign": campaign, "page": page},
            call,
        )


def _add_bb_get_cell(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_cell(ctx: Context, id: int) -> dict[str, Any]:
        """Cell metadata by id (404 from BatBase if outside membership).

        ``mass`` is the weight of the whole cell in ``mass_unit``; null when not recorded.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            row = client.get(f"cell/{id}")
            return {
                "id": entity_id(row),
                "name": row.get("name") or row.get("serial_number"),
                "serial_number": row.get("serial_number"),
                "project": project_ref(row),
                "cell_type": row.get("cell_type"),
                "mass": row.get("mass"),
                "mass_unit": "g",  # BatBase stores Cell.mass in grams
                "awaiting_review": bool(row.get("awaiting_review")),
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_get_cell", ctx, {"id": id}, call)
