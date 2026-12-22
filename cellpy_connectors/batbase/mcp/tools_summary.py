"""BatBase MCP tools: per-cycle summary of one test, read from its ``.cellpy`` file.

BatBase answers ``/api/test-experiment/<id>/summary/`` from its cache, or queues
a read on the cellpy worker (202). The tool waits a few seconds, so small files
come back in one call; after that it returns ``request``, a handle the agent
passes back. That works in every MCP client (the Tasks extension does not yet).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlparse

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import READ_ONLY, run_tool
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient

#: Asked for when the caller names no columns (what BatBase's Cycling card plots).
DEFAULT_COLUMNS = "cycle,discharge_capacity,charge_capacity,coulombic_efficiency"
ALL_COLUMNS = "all"
DEFAULT_ROWS = 200
MAX_ROWS = 1000
#: How long one call waits for the cellpy worker, and between which polls.
WAIT_SECONDS = 8.0
POLL_SECONDS = 1.0
RETRY_AFTER_SECONDS = 5
#: BatBase's answer to a handle it no longer knows.
_UNKNOWN_REQUEST = "No such read request."


def register_summary_tools(server: MCPServer) -> None:
    """Register ``bb_get_cycle_summary`` and its deprecated alias ``bb_summary_preview``."""
    _add_bb_get_cycle_summary(server)
    _add_bb_summary_preview(server)


def cycle_summary(
    client: BatBaseClient,
    test: int,
    *,
    columns: str | None = None,
    cycles: str | None = None,
    max_rows: int = DEFAULT_ROWS,
    request: str | None = None,
) -> dict[str, Any]:
    """The summary of ``test``: its rows, a handle to ask again with, or an error."""
    params = _question(columns, cycles)
    if request:
        params["request"] = request
    status, payload = client.get_cycle_summary(test, **params)
    if status == 400 and request and payload.get("error") == _UNKNOWN_REQUEST:
        # The handle expired: ask the question again.
        params = _question(columns, cycles)
        status, payload = client.get_cycle_summary(test, **params)

    deadline = time.monotonic() + WAIT_SECONDS
    while status == 202:
        params["request"] = _request_id(payload)
        if time.monotonic() + POLL_SECONDS > deadline:
            return _pending(test, payload, params["request"])
        time.sleep(POLL_SECONDS)
        status, payload = client.get_cycle_summary(test, **params)

    if status != 200:
        return _error(test, status, payload)
    return _table(test, payload, max_rows)


def _question(columns: str | None, cycles: str | None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    wanted = (columns or "").strip() or DEFAULT_COLUMNS
    if wanted.lower() != ALL_COLUMNS:
        params["columns"] = wanted
    if cycles:
        params["cycles"] = cycles
    return params


def _request_id(payload: dict[str, Any]) -> str:
    """The ``request`` parameter of BatBase's ``poll`` URL."""
    values = parse_qs(urlparse(str(payload.get("poll") or "")).query).get("request")
    if not values:
        raise ConnectorError("BatBase queued the read but gave no request id to poll with.")
    return values[0]


def _pending(test: int, payload: dict[str, Any], request: str) -> dict[str, Any]:
    return {
        "test": test,
        "status": payload.get("status") or "queued",
        "request": request,
        "retry_after_s": RETRY_AFTER_SECONDS,
        "note": "cellpy is still reading the file. Call bb_get_cycle_summary again with the same "
        "arguments plus this request.",
    }


def _error(test: int, status: int, payload: dict[str, Any]) -> dict[str, Any]:
    message = str(payload.get("error") or f"BatBase answered HTTP {status}.")
    answer = {"test": test, "error": message, "retryable": bool(payload.get("retryable"))}
    if ".cellpy file" in message:
        answer["note"] = "bb_cellpy_status shows whether the test was processed and why not."
    return answer


def _table(test: int, payload: dict[str, Any], max_rows: int) -> dict[str, Any]:
    columns = payload.get("columns") or []
    rows = payload.get("rows") or []
    shown = rows[: min(max(1, int(max_rows)), MAX_ROWS)]
    answer: dict[str, Any] = {
        "test": test,
        "columns": columns,
        "units": payload.get("units") or {},
        "rows": shown,
        "total_rows": len(rows),
        "truncated": len(shown) < len(rows) or bool(payload.get("truncated")),
        "mtime": payload.get("mtime"),
    }
    if "cycle" in columns and rows:
        at = columns.index("cycle")
        answer["first_cycle"], answer["last_cycle"] = rows[0][at], rows[-1][at]
    if payload.get("warnings"):
        answer["warnings"] = payload["warnings"]
    if answer["truncated"]:
        answer["note"] = "Not all rows are shown. Narrow `cycles` (e.g. 1-100) or raise `max_rows`."
    return answer


def _add_bb_get_cycle_summary(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_get_cycle_summary(
        ctx: Context,
        test: int,
        columns: str | None = None,
        cycles: str | None = None,
        max_rows: int = DEFAULT_ROWS,
        request: str | None = None,
    ) -> dict[str, Any]:
        """Per-cycle summary of one test (capacities, coulombic efficiency) from its .cellpy file.

        ``columns``: comma-separated names; default cycle, discharge_capacity,
        charge_capacity, coulombic_efficiency; ``all`` adds the other
        standard ones (e.g. capacity_retention). A column missing in the file is
        null, with a line in ``warnings``.
        ``cycles``: e.g. ``1-50,100``. ``max_rows`` ≤ 1000.
        Each row is a list in the order of ``columns``; see ``units``.
        ``first_cycle`` and ``last_cycle`` cover all ``total_rows``, also when
        ``truncated``. If the answer has ``request`` instead of rows, cellpy is
        still reading: call again with the same arguments plus that ``request``.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return cycle_summary(client, test, columns=columns, cycles=cycles, max_rows=max_rows, request=request)

        return run_tool("bb_get_cycle_summary", ctx, {"test": test, "columns": columns, "cycles": cycles}, call)


def _add_bb_summary_preview(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_summary_preview(
        ctx: Context,
        experiment: int,
        columns: str | None = None,
        cycles: str | None = None,
        max_rows: int = 20,
    ) -> dict[str, Any]:
        """Deprecated: use ``bb_get_cycle_summary``, which gives the same answer."""

        def call(client: BatBaseClient) -> dict[str, Any]:
            return cycle_summary(client, experiment, columns=columns, cycles=cycles, max_rows=max_rows)

        return run_tool(
            "bb_summary_preview", ctx, {"experiment": experiment, "columns": columns, "cycles": cycles}, call
        )
