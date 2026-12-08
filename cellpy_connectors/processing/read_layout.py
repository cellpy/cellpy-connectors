"""The column layout of ``read`` and the helpers every layout composes (#97).

A `TableLayout` turns a loaded cell's ``summary`` / ``steps`` frame into a
`Table`: columns, values, the retention reference and the cycles the row
filter applies to. `ColumnsLayout` is the column-oriented JSON of ``read
--file`` / test ids; BatBase's ``--files`` rows
(`cellpy_connectors.batbase.formats.FilesRowsLayout`) compose the public
helpers here. Moved out of `cellpy_connectors.processing.read`, which still
exports every public name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

from cellpy_connectors.processing.cellpy_types import FrameLike
from cellpy_connectors.processing.frames import (
    cell_unit,
    column_values,
    cycle_numbers,
    cycle_source,
    has_column,
    positive_attr,
)
from cellpy_connectors.processing.read_options import DEFAULT_SERIES, SERIES_SOURCES

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.processing.read import ReadRequest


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


# -- retention (shared by layouts) ---------------------------------------------------------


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
