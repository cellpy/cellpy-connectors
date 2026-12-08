"""Read summary, steps, or metadata from a ``.cellpy`` file as JSON.

`read_cellpy(item, request)` reads one file (`ReadInput`) with the options of
one command (`ReadRequest`). It does not write and does not call the network.
A `TableLayout` decides which columns a table gets: `ColumnsLayout` (the
default) is the column-oriented JSON of ``read --file``. A connector can bring
its own layout; BatBase's ``--files`` rows are
`cellpy_connectors.batbase.formats.FilesRowsLayout` (#62).
"""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_meta import meta_json
from cellpy_connectors.processing.cellpy_types import CellLike, FrameLike
from cellpy_connectors.processing.files import file_stamp
from cellpy_connectors.processing.frames import (
    cell_unit,
    column_values,
    cycle_numbers,
    cycle_source,
    has_column,
    positive_attr,
)
from cellpy_connectors.processing.read_options import DEFAULT_SERIES, SERIES_SOURCES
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


def _default_load_cellpy(path: Path) -> CellLike:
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


def _lookup_capacity(cycles: list[Any], capacities: list[Any], cycle: int) -> float | None:
    for current, capacity in zip(cycles, capacities, strict=False):
        if current is None or capacity is None:
            continue
        try:
            if int(current) == cycle and float(capacity) > 0:
                return float(capacity)
        except (TypeError, ValueError):
            continue
    return None


def retention_reference(
    cycles: list[Any], absolute: list[Any], retention_ref: int | None
) -> tuple[int | None, float | None, str | None]:
    """First positive discharge cycle, or ``retention_ref`` when that cycle has capacity."""
    if retention_ref is None:
        for cycle, capacity in zip(cycles, absolute, strict=False):
            if cycle is None or capacity is None:
                continue
            try:
                if float(capacity) > 0:
                    return int(cycle), float(capacity), None
            except (TypeError, ValueError):
                continue
        return None, None, "retention reference cycle is missing or has no discharge capacity"
    ref_capacity = _lookup_capacity(cycles, absolute, retention_ref)
    if ref_capacity is None:
        message = f"retention reference cycle {retention_ref} is missing or has no discharge capacity"
        return retention_ref, None, message
    return retention_ref, ref_capacity, None


def retention_values(values: list[Any], ref_capacity: float | None) -> list[Any]:
    """``values`` as % of the reference capacity (``None`` where either is missing)."""
    return [None if ref_capacity is None or value is None else value / ref_capacity * 100 for value in values]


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


class Table(NamedTuple):
    """A layout's columns and values for one file, before rows are filtered.

    ``cycles`` are the values the ``cycles`` filter and the row cap apply to.
    """

    columns: list[dict[str, Any]]
    data: dict[str, list]
    retention_ref_cycle: int | None
    cycles: list[Any]
    warnings: list[str]


class TableLayout(Protocol):
    """Which columns a ``summary`` / ``steps`` table gets, and their values."""

    def table(self, cell: object, frame: FrameLike, request: ReadRequest) -> Table: ...


# -- the column layout (``read --file`` / test ids) ---------------------------------------------


class ColumnsLayout:
    """Summary: the ``series`` vocabulary (default `DEFAULT_SERIES`) plus any extra
    cellpy ``columns``. Steps: the named ``columns``, else every step column.
    """

    def table(self, cell: object, frame: FrameLike, request: ReadRequest) -> Table:
        if request.what == "summary":
            columns, data, ref_cycle, warnings = _summary_table(
                cell, frame, request.series or DEFAULT_SERIES, request.retention_ref
            )
            if request.columns:
                extra_columns, extra_data, extra_warnings = _passthrough_columns(frame, request.columns)
                columns.extend(extra_columns)
                data.update(extra_data)
                warnings.extend(extra_warnings)
            return Table(columns, data, ref_cycle, data.get("cycle") or cycle_numbers(frame, "summary"), warnings)
        columns, data, warnings = _passthrough_columns(frame, request.columns or step_columns(frame))
        return Table(columns, data, None, cycle_numbers(frame, "steps"), warnings)


def _summary_table(
    cell: object, frame: FrameLike, series: tuple[str, ...], retention_ref: int | None
) -> tuple[list, dict, int | None, list[str]]:
    """The summary vocabulary, one series at a time; capacity retention last."""
    cycles = cycle_numbers(frame, "summary")
    absolute = (
        column_values(frame, "discharge_capacity_absolute")
        if has_column(frame, "discharge_capacity_absolute")
        else [None] * len(cycles)
    )
    ref_cycle, ref_capacity, ref_warning = retention_reference(cycles, absolute, retention_ref)
    warnings: list[str] = []
    if retention_ref is not None and "capacity_retention" in series and ref_warning:
        warnings.append(ref_warning)
    columns = []
    data: dict[str, list] = {}
    for name in series:
        column, values, warning = _summary_series(cell, frame, name, cycles)
        columns.append(column)
        data[name] = values
        if warning:
            warnings.append(warning)
    if "capacity_retention" in series:
        data["capacity_retention"] = retention_values(data.get("discharge_capacity", absolute), ref_capacity)
    return columns, data, ref_cycle, warnings


def _summary_series(cell: object, frame: FrameLike, name: str, cycles: list[Any]) -> tuple[dict, list, str | None]:
    """One summary series: its column, its values, and a warning when they are null."""
    source = cycle_source(frame, "summary") if name == "cycle" else SERIES_SOURCES[name]
    column = {"name": name, "unit": series_unit(cell, name), "source": source}
    nulls = [None] * len(cycles)
    if name == "cycle":
        return column, cycles, None
    if name == "capacity_retention":
        return column, [], None  # filled in from the reference capacity
    if name.endswith("_gravimetric") and not positive_attr(cell, "mass", "active_mass"):
        return column, nulls, "no active mass: *_gravimetric is null"
    if name.endswith("_areal") and not positive_attr(cell, "active_electrode_area", "area"):
        return column, nulls, "no electrode area: *_areal is null"
    if not has_column(frame, source):
        return column, nulls, f"column {source} is missing in this file"
    return column, column_values(frame, source), None


def _passthrough_columns(frame: FrameLike, names: tuple[str, ...]) -> tuple[list, dict, list[str]]:
    columns = []
    data: dict[str, list] = {}
    warnings: list[str] = []
    width = len(frame)
    for name in names:
        columns.append({"name": name, "unit": None, "source": name})
        if has_column(frame, name):
            data[name] = column_values(frame, name)
        else:
            warnings.append(f"column {name} is missing in this file")
            data[name] = [None] * width
    return columns, data, warnings


def step_columns(frame: FrameLike) -> tuple[str, ...]:
    """Every column of a steps frame, by name."""
    return tuple(str(name) for name in list(frame.columns))


# -- helpers for layouts (public: a connector's layout composes them) -----------------------------


def series_unit(cell: object, name: str) -> str | None:
    """The unit of a summary-vocabulary name (``%``, the cell's charge / specific units, or none)."""
    if name in {"capacity_retention", "coulombic_efficiency"}:
        return "%"
    if name.endswith("_gravimetric"):
        return cell_unit(cell, "gravimetric")
    if name.endswith("_areal"):
        return cell_unit(cell, "areal")
    if name == "cycle":
        return None
    if name in SERIES_SOURCES:
        return cell_unit(cell, "charge")
    return None


def aligned(values: list[Any], width: int) -> list[Any]:
    """``values`` cut or padded with ``None`` to ``width``."""
    if len(values) == width:
        return values
    return (values + [None] * width)[:width]


def cycle_first(names: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """``names`` with ``cycle`` moved to the front when present."""
    ordered = list(names)
    if "cycle" in ordered:
        ordered = ["cycle"] + [name for name in ordered if name != "cycle"]
    return tuple(ordered)


def vocabulary_values(
    cell: object, frame: FrameLike, name: str, cycles: list[Any], width: int
) -> tuple[str | None, list[Any], list[str]]:
    """Unit, ``width`` values and warnings for a summary-vocabulary name."""
    unit = series_unit(cell, name)
    if name == "cycle":
        return unit, aligned(cycles, width), []
    if name.endswith("_gravimetric") and not positive_attr(cell, "mass", "active_mass"):
        return unit, [None] * width, ["no active mass: *_gravimetric is null"]
    if name.endswith("_areal") and not positive_attr(cell, "active_electrode_area", "area"):
        return unit, [None] * width, ["no electrode area: *_areal is null"]
    source = SERIES_SOURCES[name]
    if not has_column(frame, source):
        return unit, [None] * width, [f"column {name} is missing in this file"]
    return unit, aligned(column_values(frame, source), width), []


def raw_values(frame: FrameLike, name: str, width: int) -> tuple[str | None, list[Any], list[str]]:
    """No unit, ``width`` values and warnings for a cellpy column read as is."""
    if not has_column(frame, name):
        return None, [None] * width, [f"column {name} is missing in this file"]
    return None, aligned(column_values(frame, name), width), []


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
    load: Callable[[Path], Any] = _default_load_cellpy,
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
