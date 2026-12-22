"""BatBase MCP tools: results and data: readings, file pointers, cellpy status."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import READ_ONLY, entity_id, list_page, run_tool
from cellpy_connectors.batbase.mcp.session import PAGE_SIZE_MAX
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_data_tools(server: MCPServer) -> None:
    """Register ``bb_list_readings``, ``bb_list_files``, ``bb_cellpy_status``, in this order."""
    _add_bb_list_readings(server)
    _add_bb_list_files(server)
    _add_bb_cellpy_status(server)


def _add_bb_list_readings(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_readings(
        ctx: Context,
        experiment: int | None = None,
        name: str | None = None,
        source: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Check-up / observation readings."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            filters: dict[str, Any] = {}
            if experiment is not None:
                filters["experiment"] = experiment
            if name:
                filters["name"] = name
            if source:
                filters["source"] = source
            items, meta = list_page(client, "test-observation", page=page, page_size=page_size, **filters)
            return {
                "items": [
                    {
                        "id": entity_id(r),
                        "experiment": r.get("experiment"),
                        "name": r.get("name"),
                        "value": r.get("value"),
                        "unit": r.get("unit"),
                        "source": r.get("source"),
                    }
                    for r in items
                ],
                **meta,
            }

        return run_tool(
            "bb_list_readings",
            ctx,
            {"experiment": experiment, "name": name, "source": source, "page": page},
            call,
        )


def _add_bb_list_files(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_list_files(ctx: Context, experiment: int) -> dict[str, Any]:
        """File pointers for one experiment (URIs only — no bytes)."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            items, meta = list_page(
                client,
                "test-data-file",
                page=1,
                page_size=PAGE_SIZE_MAX,
                experiment=experiment,
            )
            return {
                "items": [
                    {
                        "id": f.get("id"),
                        "kind": f.get("kind"),
                        "uri": f.get("uri"),
                        "order": f.get("order"),
                        "size": f.get("size"),
                        "mtime": f.get("mtime"),
                        "is_primary": f.get("is_primary"),
                    }
                    for f in items
                ],
                **meta,
            }

        return run_tool("bb_list_files", ctx, {"experiment": experiment}, call)


def _add_bb_cellpy_status(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_cellpy_status(
        ctx: Context,
        experiment: int | None = None,
        cell: int | None = None,
    ) -> dict[str, Any]:
        """Whether the cell has a cellpy file, which test holds it, and the latest ProcessingRun outcome.

        BatBase can keep one cellpy file per cell, registered on just one of the
        cell's tests, so files are looked up on every test of the cell. Each
        file names the test that holds it.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            if experiment is None and cell is None:
                return {"error": "Pass experiment and/or cell."}
            files, file_cell = _cellpy_files_of_cell(client, experiment, cell)
            runs_filters: dict[str, Any] = {}
            if experiment is not None:
                runs_filters["experiment"] = experiment
            if cell is not None:
                runs_filters["cell"] = cell
            run_error = None
            try:
                runs, _ = list_page(
                    client,
                    "test-processing-run",
                    page=1,
                    page_size=5,
                    **runs_filters,
                )
            except ConnectorError as exc:
                runs = []
                run_error = str(exc)
            latest = runs[0] if runs else None
            detail = None
            if latest and latest.get("id") is not None:
                try:
                    detail = client.get(f"test-processing-run/{latest['id']}")
                except ConnectorError:
                    detail = latest
            source = detail or latest or {}
            return {
                "experiment": experiment,
                "cell": file_cell,
                "has_cellpy_file": bool(files),
                "cellpy_files": files,
                "latest_run": (
                    {
                        "id": source.get("id"),
                        "status": source.get("status"),
                        "error": source.get("error"),
                        "updated_at": source.get("updated_at"),
                        "tests": source.get("tests"),
                    }
                    if latest
                    else None
                ),
                "processing_run_api_error": run_error,
            }

        return run_tool(
            "bb_cellpy_status",
            ctx,
            {"experiment": experiment, "cell": cell},
            call,
        )


def _cellpy_files_of_cell(
    client: BatBaseClient, experiment: int | None, cell: int | None
) -> tuple[list[dict[str, Any]], Any]:
    """Cellpy file pointers on any test of the cell, each with the test that holds it.

    With only ``experiment``, its cell is read from the test first. A test with
    no cell gives that test's own files. Returns ``(files, cell)``.
    """
    if cell is None:
        row = client.get(f"test-experiment/{experiment}")
        cell = row.get("device")
        if cell is None:
            return _cellpy_files([row]), None
    tests: list[Any] = []
    page = 1
    while True:
        rows, meta = list_page(client, "test-experiment", page=page, page_size=PAGE_SIZE_MAX, cell=cell)
        tests.extend(rows)
        if not meta["next"] or not rows:
            return _cellpy_files(tests), cell
        page += 1


def _cellpy_files(tests: list[Any]) -> list[dict[str, Any]]:
    return [
        {"id": f.get("id"), "uri": f.get("uri"), "test": entity_id(t)}
        for t in tests
        for f in (t.get("files") or [])
        if str(f.get("kind")) == "cellpy"
    ]
