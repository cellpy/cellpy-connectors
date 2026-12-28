"""BatBase MCP tools: tests (experiments): list and detail."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import DATA_TAG, READ_ONLY, entity_id, list_page, run_tool
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_test_tools(server: MCPServer) -> None:
    """Register ``bb_list_tests``, ``bb_get_test``, in this order."""
    _add_bb_list_tests(server)
    _add_bb_get_test(server)


def _add_bb_list_tests(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_tests(
        ctx: Context,
        cell: int | None = None,
        campaign: str | None = None,
        project: int | None = None,
        batch: int | None = None,
        processed: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """List electrochemical experiments (tests) by cell, project, batch or campaign code.

        ``processed=true`` lists only tests whose data is in a .cellpy file (what
        bb_get_cycle_summary reads), ``false`` only the others. ``cellpy_status``
        tells how that file stands: current, stale (out of date), settling, never,
        no_raw, queued, running or failed.
        Filters narrow what the user may see: a foreign id gives an empty list.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if cell is not None:
                filters["cell"] = cell
            if project is not None:
                filters["project"] = project
            if batch is not None:
                filters["batch"] = batch
            if campaign:
                filters["campaign"] = campaign
            if processed is not None:
                filters["processed"] = "true" if processed else "false"
            items, meta = list_page(client, "test-experiment", page=page, page_size=page_size, **filters)
            if processed is not None and any("has_cellpy" not in t for t in items):
                # An older BatBase ignores the filter and answers with every test.
                raise ConnectorError(
                    "This BatBase cannot filter on processed tests yet; leave out `processed` and read `cellpy_status`."
                )
            return {
                "items": [
                    {
                        "id": entity_id(t),
                        "label": t.get("label") or t.get("name") or t.get("external_test_id"),
                        "status": t.get("status"),
                        "device": t.get("device"),
                        "processed": t.get("has_cellpy"),
                        "cellpy_status": t.get("cellpy_status"),
                    }
                    for t in items
                ],
                **meta,
            }

        return run_tool(
            "bb_list_tests",
            ctx,
            {
                "cell": cell,
                "campaign": campaign,
                "project": project,
                "batch": batch,
                "processed": processed,
                "page": page,
            },
            call,
        )


def _add_bb_get_test(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_test(ctx: Context, id: int) -> dict[str, Any]:
        """Experiment detail including specific_basis and nested file URIs."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            row = client.get(f"test-experiment/{id}")
            files = [
                {
                    "id": f.get("id"),
                    "kind": f.get("kind"),
                    "uri": f.get("uri"),
                    "order": f.get("order"),
                    "size": f.get("size"),
                    "mtime": f.get("mtime"),
                }
                for f in (row.get("files") or [])
            ]
            return {
                "id": row.get("id"),
                "label": row.get("label") or row.get("name") or row.get("external_test_id"),
                "status": row.get("status"),
                "device": row.get("device"),
                "device_uuid": row.get("device_uuid"),
                "specific_basis": row.get("specific_basis"),
                "awaiting_review": bool(row.get("awaiting_review")),
                "files": files,
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_get_test", ctx, {"id": id}, call)
