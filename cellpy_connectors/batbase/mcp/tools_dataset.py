"""BatBase MCP tools: export joined records to a CSV file (BatBase #1443).

BatBase's ``/api/dataset/`` gives one table along slurry → electrode sheet →
electrode → cell → test. ``bb_export_dataset`` writes it to a file on the
computer the server runs on, so a large table does not pass through the agent.
That only helps when the agent runs on the same computer, so the tools are
registered with ``batbase-mcp --stdio`` only.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations

from cellpy_connectors.batbase.mcp.common import READ_ONLY, run_tool
from cellpy_connectors.batbase.settings import MCP_EXPORT_DIR_ENV_VAR, BatBaseSettings
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient

RowLevel = Literal["sheet", "electrode", "cell", "test"]
#: Adds a new file on this computer; never changes one, and nothing in BatBase.
WRITES_NEW_FILE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
PREVIEW_ROWS = 5
MAX_SAME_NAME = 1000
_FILE_NAME = re.compile(r"\w[\w .-]{0,99}")
#: A spreadsheet runs a cell that starts with one of these as a formula.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

INSTRUCTIONS = """\
Correlations across the chain (e.g. porosity against slurry water content):
bb_dataset_columns lists what a joined table can hold, bb_export_dataset writes
it to a new CSV file on this computer (nothing changes in BatBase) for you to
analyse with code. Choose `per`
after what varies: one row per sheet for slurry against sheet. With a finer
level the same sheet is repeated on many rows and counts too many times.
"""


def register_dataset_tools(server: MCPServer) -> None:
    """Register ``bb_dataset_columns`` and ``bb_export_dataset``."""
    _add_bb_dataset_columns(server)
    _add_bb_export_dataset(server)


def dataset_columns(client: BatBaseClient, per: str) -> list[dict[str, Any]]:
    """The columns BatBase offers for the row level ``per``."""
    payload = _get(client, "dataset/columns", per=per)
    return list(payload.get("columns") or [])


def export_dataset(
    client: BatBaseClient,
    per: str,
    *,
    project: int | None = None,
    columns: str | None = None,
    filename: str | None = None,
) -> dict[str, Any]:
    """Write the table to a new CSV file; returns its path and what is in it."""
    stem = _file_stem(filename or f"batbase-{per}-{date.today().isoformat()}")
    question: dict[str, Any] = {"per": per}
    if project is not None:
        question["project"] = project
    if columns and columns.strip():
        question["columns"] = columns.strip()

    names: list[str] = []
    rows: list[list[Any]] = []
    for page in _pages(client, question):
        names = page["columns"]
        rows.extend(page["rows"])

    units = {c["name"]: c["unit"] for c in dataset_columns(client, per) if c.get("unit")}
    path = _write_csv(stem, names, rows)
    return {
        "path": str(path),
        "per": per,
        "row_count": len(rows),
        "columns": names,
        "units": {name: units[name] for name in names if name in units},
        "empty_columns": [name for at, name in enumerate(names) if all(row[at] is None for row in rows)],
        "first_rows": rows[:PREVIEW_ROWS],
    }


def _get(client: BatBaseClient, endpoint: str, **params: Any) -> dict[str, Any]:
    try:
        payload = client.get(endpoint, **params)
    except ConnectorError as exc:
        if exc.status_code == 404:
            raise ConnectorError(
                "This BatBase has no joined dataset (/api/dataset/); it needs a newer version."
            ) from exc
        raise
    if not isinstance(payload, dict):
        raise ConnectorError(f"Unexpected answer from BatBase's /api/{endpoint}/.")
    return payload


def _pages(client: BatBaseClient, question: dict[str, Any]) -> Iterator[dict[str, Any]]:
    number = 1
    while True:
        page = _get(client, "dataset", **question, page=number)
        yield page
        if not page.get("next"):
            return
        number += 1


def _file_stem(filename: str) -> str:
    stem = filename.strip().removesuffix(".csv")
    if not _FILE_NAME.fullmatch(stem):
        raise ConnectorError(
            "filename must be a plain name (letters, digits, space, '-', '_', '.'), without a folder. "
            f"The folder is set by {MCP_EXPORT_DIR_ENV_VAR}."
        )
    return stem


def _write_csv(stem: str, names: list[str], rows: list[list[Any]]) -> Path:
    """Write ``<stem>.csv``, or ``<stem>-2.csv`` and so on when that name is taken."""
    folder = Path(BatBaseSettings.from_env().mcp_export_dir).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for number in range(1, MAX_SAME_NAME + 1):
            path = folder / (f"{stem}.csv" if number == 1 else f"{stem}-{number}.csv")
            try:
                # "x" never overwrites. The BOM makes Excel read µ and ² correctly.
                file = path.open("x", encoding="utf-8-sig", newline="")
            except FileExistsError:
                continue
            with file:
                writer = csv.writer(file)
                writer.writerow(names)
                writer.writerows([_cell(value) for value in row] for row in rows)
            return path.resolve()
    except OSError as exc:
        raise ConnectorError(f"Could not write to {folder}: {exc.strerror or exc}") from exc
    raise ConnectorError(f"{folder} already has {MAX_SAME_NAME} files named {stem}. Give another filename.")


def _cell(value: object) -> object:
    """Text that a spreadsheet would run as a formula gets a leading ``'``."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _add_bb_dataset_columns(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_dataset_columns(ctx: Context, per: RowLevel = "test") -> dict[str, Any]:
        """Columns that bb_export_dataset can write for one row level, with unit and description.

        ``per``: what one row is: sheet, electrode, cell or test.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return {"per": per, "columns": dataset_columns(client, per)}

        return run_tool("bb_dataset_columns", ctx, {"per": per}, call)


def _add_bb_export_dataset(server: MCPServer) -> None:
    @server.tool(annotations=WRITES_NEW_FILE)
    def bb_export_dataset(
        ctx: Context,
        per: RowLevel = "test",
        project: int | None = None,
        columns: str | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        """Write joined slurry, sheet, electrode, cell and test data to a new CSV file on this computer.

        For correlations across the chain, e.g. porosity against water content.
        ``per``: what one row is: sheet, electrode, cell or test. Take the level
        of the coarsest thing you compare, so nothing is counted twice.
        ``project``: project id. ``columns``: comma-separated names from
        bb_dataset_columns; default all. ``filename``: a plain name, no folder.
        Never overwrites: a taken name gets a number.
        Returns ``path``, ``row_count``, ``units``, ``empty_columns`` and the
        ``first_rows``. An empty value means not recorded, or no access (then
        the part is in the column hidden_parts); it never means zero.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return export_dataset(client, per, project=project, columns=columns, filename=filename)

        return run_tool("bb_export_dataset", ctx, {"per": per, "project": project, "columns": columns}, call)
