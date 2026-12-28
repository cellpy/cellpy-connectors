"""BatBase MCP tools: test protocols and slurries."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import DATA_TAG, READ_ONLY, entity_id, list_page, project_ref, run_tool

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_material_tools(server: MCPServer) -> None:
    """Register ``bb_list_protocols``, ``bb_get_protocol``, ``bb_list_slurries``, ``bb_get_slurry``, in this order."""
    _add_bb_list_protocols(server)
    _add_bb_get_protocol(server)
    _add_bb_list_slurries(server)
    _add_bb_get_slurry(server)


def _add_bb_list_protocols(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_protocols(
        ctx: Context,
        search: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """List test protocols."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if search:
                filters["search"] = search
            items, meta = list_page(client, "test-protocol", page=page, page_size=page_size, **filters)
            return {
                "items": [
                    {
                        "id": entity_id(p),
                        "name": p.get("name"),
                        "code": p.get("code"),
                    }
                    for p in items
                ],
                **meta,
            }

        return run_tool("bb_list_protocols", ctx, {"search": search, "page": page}, call)


def _add_bb_get_protocol(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_protocol(ctx: Context, id: int) -> dict[str, Any]:
        """Protocol detail with versions summary."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            row = client.get(f"test-protocol/{id}")
            versions = row.get("versions") or []
            return {
                "id": row.get("id"),
                "name": row.get("name"),
                "code": row.get("code"),
                "versions": [
                    {
                        "id": v.get("id"),
                        "version": v.get("version"),
                        "pk": v.get("pk"),
                    }
                    for v in versions
                ],
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_get_protocol", ctx, {"id": id}, call)


def _add_bb_list_slurries(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_slurries(
        ctx: Context,
        project: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """List slurries visible to the token user."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if project is not None:
                filters["project"] = project
            items, meta = list_page(client, "slurry", page=page, page_size=page_size, **filters)
            return {
                "items": [
                    {
                        "id": entity_id(s),
                        "name": s.get("name"),
                        "project": project_ref(s),
                    }
                    for s in items
                ],
                **meta,
            }

        return run_tool("bb_list_slurries", ctx, {"project": project, "page": page}, call)


def _measured(row: dict[str, Any]) -> dict[str, Any]:
    """The slurry's measured properties as numbers (BatBase sends decimals as text)."""

    def number(name: str) -> float | None:
        value = row.get(name)
        return None if value is None else float(value)

    return {
        "solid_content": number("solid_content"),
        "solid_content_unit": "wt%",
        "density": number("density"),
        "density_unit": "g/cm³",
    }


def _add_bb_get_slurry(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_slurry(ctx: Context, id: int) -> dict[str, Any]:
        """What a slurry is made of: materials, solvents, masses and shares.

        ``composition`` holds the recorded masses (mg), each material's share of the
        dry mass (wt%), planned values (``target_*``) and the solid content calculated
        from the masses; ``measured`` holds the measured values. ``not_weighed`` names
        materials without a mass; the totals lack them. Null means not recorded.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            row = client.get(f"slurry/{id}")
            project = project_ref(row)
            composition = row.get("composition")
            note = {} if composition else {"note": "This BatBase does not give the composition of a slurry yet."}
            return {
                "id": entity_id(row),
                "name": row.get("name"),
                "project": project,
                "composition": composition,
                "measured": _measured(row),
                **note,
                "data_tag": DATA_TAG,
                "row": {
                    "id": entity_id(row),
                    "name": row.get("name"),
                    "project": project,
                    **({"is_draft": row["is_draft"]} if isinstance(row, dict) and "is_draft" in row else {}),
                },
            }

        return run_tool("bb_get_slurry", ctx, {"id": id}, call)
