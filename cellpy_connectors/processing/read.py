"""Read summary, steps, or metadata from a ``.cellpy`` file as JSON.

`read_cellpy(item, request)` reads one file (`ReadInput`) with the options of
one command (`ReadRequest`). It does not write and does not call the network.
A `TableLayout` decides which columns a table gets: `ColumnsLayout` (the
default) is the column-oriented JSON of ``read --file``. A connector can bring
its own layout; BatBase's ``--files`` rows are
`cellpy_connectors.batbase.formats.FilesRowsLayout` (#62). The layouts and
their helpers live in `cellpy_connectors.processing.read_layout` (#97) and are
exported here too.
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_meta import meta_json
from cellpy_connectors.processing.cellpy_types import CellLike, FrameLike
from cellpy_connectors.processing.files import file_stamp
from cellpy_connectors.processing.frames import (
    has_column,
)
from cellpy_connectors.processing.read_layout import ColumnsLayout as ColumnsLayout  # moved in #97; still exported here
from cellpy_connectors.processing.read_layout import Table as Table
from cellpy_connectors.processing.read_layout import TableLayout as TableLayout
from cellpy_connectors.processing.read_layout import aligned as aligned
from cellpy_connectors.processing.read_layout import cycle_first as cycle_first
from cellpy_connectors.processing.read_layout import raw_values as raw_values
from cellpy_connectors.processing.read_layout import retention_reference as retention_reference
from cellpy_connectors.processing.read_layout import retention_values as retention_values
from cellpy_connectors.processing.read_layout import series_unit as series_unit
from cellpy_connectors.processing.read_layout import step_columns as step_columns
from cellpy_connectors.processing.read_layout import vocabulary_values as vocabulary_values
from cellpy_connectors.processing.slices import match_compact_test_ids

__all__ = [
    "ColumnsLayout",
    "ReadInput",
    "ReadRequest",
    "ReadResult",
    "Table",
    "TableLayout",
    "aligned",
    "cycle_first",
    "meta_json",
    "raw_values",
    "read_cellpy",
    "retention_reference",
    "retention_values",
    "series_unit",
    "step_columns",
    "vocabulary_values",
]


def default_load_cellpy(path: Path) -> CellLike:
    """Open a ``.cellpy`` for ``read``. v9 (zip) files are opened without raw rows.

    ``read`` needs steps, summary and metadata only; a cell built from many raw
    files can hold far more raw rows than fit in memory. HDF5 files have no
    raw-less load.
    """
    import cellpy

    if zipfile.is_zipfile(path):
        return cellpy.get(str(path), load_raw=False)
    return cellpy.get(str(path))


def _frame(cell: object, what: str) -> FrameLike:
    data = getattr(cell, "data", None)
    if data is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    frame = getattr(data, what, None)
    if frame is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    return frame


def _slice_frame_for_uris(
    cell: object,
    frame: FrameLike | None,
    what: str,
    *,
    test_id: int,
    raw_uris: tuple[str, ...],
    path_map: list[tuple[str, str]],
) -> FrameLike:
    """Filter summary/steps to the compact ids that match ``raw_uris`` (one test of a cell-level file).

    Requires a ``test_id`` column on the frame. Cycle-number fallbacks are not
    used: cycle indices restart per test in campaign files, so filtering by
    ``cycle_num`` alone would keep sibling experiments' rows.
    """
    data = getattr(cell, "data", None)
    raw_files = getattr(data, "raw_data_files", None) or []
    matched = match_compact_test_ids(raw_files, {test_id: raw_uris}, path_map)
    tids = matched.get(test_id) or []
    if not tids:
        raise ProcessingError(
            f"Test {test_id}: none of its raw files matched the .cellpy file."
        )
    if frame is None or not has_column(frame, "test_id"):
        raise ProcessingError(
            f"Test {test_id}: {what} has no test_id column; cannot select one "
            "experiment from this cell-level .cellpy file."
        )
    return frame[frame["test_id"].isin(tids)]


def _select_rows(
    cycles: list[Any], wanted: Callable[[int], bool] | None, max_rows: int | None
) -> tuple[list[int], bool]:
    chosen = []
    for index, cycle in enumerate(cycles):
        if wanted is not None:
            if cycle is None:
                continue
            try:
                number = int(cycle)
            except (TypeError, ValueError):
                continue
            if not wanted(number):
                continue
        chosen.append(index)
    if max_rows is None:
        return chosen, False
    truncated = len(chosen) > max_rows
    return chosen[:max_rows], truncated


# -- what to read: one command's options, one file --------------------------------------------


@dataclass(frozen=True)
class ReadRequest:
    """The options of one ``read`` command, shared by every file it reads.

    ``what`` is ``summary``, ``steps`` or ``meta``. ``series`` (summary
    vocabulary) and ``columns`` (cellpy columns) select what to print; what
    ``None`` means depends on the layout. ``cycles`` filters rows by cycle
    number, ``max_rows`` caps them (``None``: no cap). ``path_map`` resolves raw
    URIs when a cell-level file is sliced to one test (`ReadInput.raw_uris`).
    """

    what: str
    series: tuple[str, ...] | None = None
    columns: tuple[str, ...] | None = None
    cycles: Callable[[int], bool] | None = None
    retention_ref: int | None = None
    max_rows: int | None = None
    path_map: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class ReadInput:
    """One file to read. ``raw_uris`` (with ``test_id``) selects one test inside a cell-level file."""

    path: Path
    uri: str
    test_id: int | None = None
    raw_uris: tuple[str, ...] = ()


@dataclass
class ReadResult:
    """JSON for one ``read`` input (`as_dict`: the column layout's JSON)."""

    ok: bool
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    test_id: int | None = None
    uri: str | None = None
    path: str | None = None
    size: int | None = None
    mtime: str | None = None
    what: str | None = None
    columns: list[dict[str, Any]] | None = None
    data: dict[str, list] | None = None
    meta: dict[str, Any] | None = None
    retention_ref_cycle: int | None = None
    rows: int | None = None
    truncated: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": self.ok,
            "error": self.error,
            "warnings": self.warnings,
            "test_id": self.test_id,
            "uri": self.uri,
            "path": self.path,
            "size": self.size,
            "mtime": self.mtime,
            "what": self.what,
        }
        if self.what == "meta":
            payload["meta"] = self.meta
            return payload
        payload["columns"] = self.columns
        payload["data"] = self.data
        if self.what == "summary":
            payload["retention_ref_cycle"] = self.retention_ref_cycle
        payload["rows"] = self.rows
        payload["truncated"] = self.truncated
        return payload


def _slice_columns(columns: list[dict], data: dict[str, list], indexes: list[int]) -> dict[str, list]:
    return {column["name"]: [data[column["name"]][index] for index in indexes] for column in columns}


def read_cellpy(
    item: ReadInput,
    request: ReadRequest,
    *,
    layout: TableLayout | None = None,
    load: Callable[[Path], Any] = default_load_cellpy,
) -> ReadResult:
    """Read one ``.cellpy`` file. Does not write and does not call the network.

    ``layout`` (default `ColumnsLayout`) builds the table; rows are then
    filtered by ``request.cycles`` and capped at ``request.max_rows``.
    ``item.raw_uris`` (with ``item.test_id``) first slices a cell-level file to
    one test, via the same URI → compact-id match as check-up
    ``readings_tests``. Any failure is reported in the result, never raised.
    """
    result = ReadResult(ok=True, test_id=item.test_id, uri=item.uri, what=request.what, path=str(item.path))
    if not item.path.exists():
        result.ok = False
        result.error = f"FileNotFoundError: {item.path} not found"
        return result
    try:
        result.size, result.mtime = file_stamp(item.path)
        cell = load(item.path)
        if request.what == "meta":
            result.meta = meta_json(cell, item.path)
            return result
        table = (layout or ColumnsLayout()).table(cell, _read_frame(cell, item, request), request)
        result.retention_ref_cycle = table.retention_ref_cycle
        indexes, truncated = _select_rows(table.cycles, request.cycles, request.max_rows)
        result.columns = table.columns
        result.data = _slice_columns(table.columns, table.data, indexes)
        result.rows = len(indexes)
        result.truncated = truncated
        result.warnings = list(dict.fromkeys(table.warnings))
    except Exception as exc:  # noqa: BLE001 - reported in the result
        result.ok = False
        result.error = f"{type(exc).__name__}: {exc}"
        result.columns = None
        result.data = None
        result.meta = None
        result.rows = None
        result.truncated = None
        result.warnings = []
    return result


def _read_frame(cell: object, item: ReadInput, request: ReadRequest) -> FrameLike:
    """The ``summary`` / ``steps`` frame, sliced to one test when ``item.raw_uris`` is set."""
    frame = _frame(cell, request.what)
    if not item.raw_uris:
        return frame
    if item.test_id is None:
        raise ProcessingError("raw_uris requires a test_id")
    return _slice_frame_for_uris(
        cell, frame, request.what, test_id=item.test_id, raw_uris=item.raw_uris, path_map=request.path_map
    )
