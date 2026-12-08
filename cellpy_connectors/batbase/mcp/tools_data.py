"""BatBase MCP tools: results and data: readings, file pointers, cellpy status, summary preview."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import READ_ONLY, entity_id, list_page, run_tool
from cellpy_connectors.batbase.mcp.session import PAGE_SIZE_MAX, SUMMARY_MAX_ROWS
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


def register_data_tools(server: MCPServer) -> None:
    """Register ``bb_list_readings``, ``bb_list_files``, ``bb_cellpy_status``, ``bb_summary_preview``, in this order."""
    _add_bb_list_readings(server)
    _add_bb_list_files(server)
    _add_bb_cellpy_status(server)
    _add_bb_summary_preview(server)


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
        """Whether a cellpy file pointer exists and the latest ProcessingRun outcome."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            if experiment is None and cell is None:
                return {"error": "Pass experiment and/or cell."}
            files: list[Any] = []
            if experiment is not None:
                files, _ = list_page(
                    client,
                    "test-data-file",
                    page=1,
                    page_size=20,
                    experiment=experiment,
                    kind="cellpy",
                )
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
                "cell": cell,
                "has_cellpy_file": any(str(f.get("kind")) == "cellpy" for f in files),
                "cellpy_files": [{"id": f.get("id"), "uri": f.get("uri")} for f in files],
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


def _add_bb_summary_preview(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_summary_preview(
        ctx: Context,
        experiment: int,
        columns: str | None = None,
        cycles: str | None = None,
        max_rows: int = 20,
        poll_attempts: int = 5,
    ) -> dict[str, Any]:
        """Poll ``/api/test-experiment/<id>/summary/``; return a capped slice.

        Never loads raw cycler series into this process. ``max_rows`` ≤ 50.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            rows_cap = min(max(1, int(max_rows)), SUMMARY_MAX_ROWS)
            params: dict[str, Any] = {}
            if columns:
                params["columns"] = columns
            if cycles:
                params["cycles"] = cycles
            path = f"test-experiment/{experiment}/summary"
            attempt = 0
            payload = client.get(path, **params)
            while isinstance(payload, dict) and payload.get("poll") and attempt < max(0, poll_attempts - 1):
                attempt += 1
                time.sleep(min(2.0, 0.5 * attempt))
                poll = payload.get("poll") or ""
                if "request=" in poll:
                    parsed = urlparse(poll)
                    req = next(iter(parse_qs(parsed.query).get("request", [])), None)
                    if req:
                        params = {**params, "request": req}
                payload = client.get(path, **params)
            if isinstance(payload, dict) and payload.get("poll"):
                return {
                    "status": payload.get("status") or "pending",
                    "poll": payload.get("poll"),
                    "note": "Still running on the cellpy worker; call again later.",
                }
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                sliced = data[:rows_cap]
                return {
                    "test": experiment,
                    "rows": sliced,
                    "row_count": len(sliced),
                    "truncated": len(data) > rows_cap,
                    "total_rows": len(data),
                }
            if isinstance(payload, dict):
                preview = {k: payload[k] for k in list(payload)[:20]}
                return {"test": experiment, "preview": preview, "row_cap": rows_cap}
            return {"test": experiment, "payload": payload}

        return run_tool(
            "bb_summary_preview",
            ctx,
            {"experiment": experiment, "columns": columns, "cycles": cycles},
            call,
        )
