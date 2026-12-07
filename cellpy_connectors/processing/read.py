"""Read summary, steps, or metadata from a ``.cellpy`` file as JSON.

`read_cellpy` does not write and does not call the network.
``layout="columns"`` gives column-oriented JSON; ``layout="rows"`` gives the
row-oriented shape BatBase's worker reads (``--files``).
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.files import distribution_version, file_stamp
from cellpy_connectors.processing.frames import (
    cell_unit,
    column_values,
    cycle_numbers,
    cycle_source,
    has_column,
    is_missing,
    json_scalar,
    positive_attr,
)
from cellpy_connectors.processing.read_options import DEFAULT_SERIES, META_KEYS, SERIES_SOURCES
from cellpy_connectors.processing.slices import match_compact_test_ids


def _default_load_cellpy(path: Path):
    """Open a ``.cellpy`` for ``read``. v9 (zip) files are opened without raw rows.

    ``read`` needs steps, summary and metadata only; a cell built from many raw
    files can hold far more raw rows than fit in memory. HDF5 files have no
    raw-less load.
    """
    import cellpy

    if zipfile.is_zipfile(path):
        return cellpy.get(str(path), load_raw=False)
    return cellpy.get(str(path))


def _frame(cell, what: str):
    data = getattr(cell, "data", None)
    if data is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    frame = getattr(data, what, None)
    if frame is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    return frame


def _slice_frame_for_uris(
    cell,
    frame,
    what: str,
    *,
    test_id: int,
    raw_uris: tuple[str, ...],
    path_map: list[tuple[str, str]],
):
    """Filter summary/steps to compact ids that match ``raw_uris`` (batbase graphs).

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


def _retention_reference(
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


def _summary_columns(cell, frame, series: tuple[str, ...], retention_ref: int | None) -> tuple[list, dict, int | None, list[str]]:
    cycles = cycle_numbers(frame, "summary")
    absolute = (
        column_values(frame, "discharge_capacity_absolute")
        if has_column(frame, "discharge_capacity_absolute")
        else [None] * len(cycles)
    )
    ref_cycle, ref_capacity, ref_warning = _retention_reference(cycles, absolute, retention_ref)
    warning: list[str] = []
    if retention_ref is not None and "capacity_retention" in series and ref_warning:
        warning.append(ref_warning)

    columns = []
    data: dict[str, list] = {}
    for name in series:
        source = cycle_source(frame, "summary") if name == "cycle" else SERIES_SOURCES[name]
        if name == "cycle":
            unit = None
        elif name == "capacity_retention" or name == "coulombic_efficiency":
            unit = "%"
        elif name.endswith("_gravimetric"):
            unit = cell_unit(cell, "gravimetric")
        elif name.endswith("_areal"):
            unit = cell_unit(cell, "areal")
        else:
            unit = cell_unit(cell, "charge")
        columns.append({"name": name, "unit": unit, "source": source})
        if name == "cycle":
            data[name] = cycles
            continue
        if name == "capacity_retention":
            data[name] = []
            continue
        if name.endswith("_gravimetric") and not positive_attr(cell, "mass", "active_mass"):
            warning.append("no active mass: *_gravimetric is null")
            data[name] = [None] * len(cycles)
            continue
        if name.endswith("_areal") and not positive_attr(cell, "active_electrode_area", "area"):
            warning.append("no electrode area: *_areal is null")
            data[name] = [None] * len(cycles)
            continue
        if not has_column(frame, source):
            warning.append(f"column {source} is missing in this file")
            data[name] = [None] * len(cycles)
            continue
        data[name] = column_values(frame, source)
    if "capacity_retention" in series:
        values = data.get("discharge_capacity")
        if values is None:
            values = absolute
        data["capacity_retention"] = [
            None if ref_capacity is None or value is None else value / ref_capacity * 100 for value in values
        ]
    return columns, data, ref_cycle, warning


def _passthrough_columns(frame, names: tuple[str, ...]) -> tuple[list, dict, list[str]]:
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


def _step_columns(frame) -> tuple[str, ...]:
    return tuple(str(name) for name in list(frame.columns))


def _series_unit(cell, name: str) -> str | None:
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


def _aligned(values: list[Any], width: int) -> list[Any]:
    if len(values) == width:
        return values
    return (values + [None] * width)[:width]


def _cycle_first(names: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    ordered = list(names)
    if "cycle" in ordered:
        ordered = ["cycle"] + [name for name in ordered if name != "cycle"]
    return tuple(ordered)


def _vocabulary_values(
    cell, frame, name: str, cycles: list[Any], width: int
) -> tuple[str | None, list[Any], list[str]]:
    unit = _series_unit(cell, name)
    if name == "cycle":
        return unit, _aligned(cycles, width), []
    if name.endswith("_gravimetric") and not positive_attr(cell, "mass", "active_mass"):
        return unit, [None] * width, ["no active mass: *_gravimetric is null"]
    if name.endswith("_areal") and not positive_attr(cell, "active_electrode_area", "area"):
        return unit, [None] * width, ["no electrode area: *_areal is null"]
    source = SERIES_SOURCES[name]
    if not has_column(frame, source):
        return unit, [None] * width, [f"column {name} is missing in this file"]
    return unit, _aligned(column_values(frame, source), width), []


def _raw_values(frame, name: str, width: int) -> tuple[str | None, list[Any], list[str]]:
    if not has_column(frame, name):
        return None, [None] * width, [f"column {name} is missing in this file"]
    return None, _aligned(column_values(frame, name), width), []


def _batbase_table(
    cell, frame, what: str, names: tuple[str, ...] | None, retention_ref: int | None
) -> tuple[list, dict, int | None, list[str]]:
    """Columns for BatBase's row layout.

    ``names is None`` selects the summary vocabulary, or every step column.
    Names in ``SERIES_SOURCES`` are translated. Any other name is read from
    the frame. ``cycle`` is first when it is in the selection.
    """
    if names is None:
        names = DEFAULT_SERIES if what == "summary" else _step_columns(frame)
    names = _cycle_first(names)
    width = len(frame)
    cycles = _aligned(cycle_numbers(frame, what), width)
    if has_column(frame, "discharge_capacity_absolute"):
        absolute = _aligned(column_values(frame, "discharge_capacity_absolute"), width)
    else:
        absolute = [None] * width
    ref_cycle, ref_capacity, ref_warning = _retention_reference(cycles, absolute, retention_ref)
    columns: list[dict[str, str | None]] = []
    data: dict[str, list] = {}
    warnings: list[str] = []
    if "capacity_retention" in names and ref_warning:
        warnings.append(ref_warning)
    for name in names:
        if name == "capacity_retention":
            columns.append({"name": name, "unit": "%", "source": "derived"})
            continue
        if name in SERIES_SOURCES:
            unit, values, notes = _vocabulary_values(cell, frame, name, cycles, width)
            source = cycle_source(frame, what) if name == "cycle" else SERIES_SOURCES[name]
        else:
            unit, values, notes = _raw_values(frame, name, width)
            source = name
        warnings.extend(notes)
        columns.append({"name": name, "unit": unit, "source": source})
        data[name] = values
    if any(column["name"] == "capacity_retention" for column in columns):
        base = data.get("discharge_capacity", absolute)
        data["capacity_retention"] = [
            None if ref_capacity is None or value is None else value / ref_capacity * 100 for value in base
        ]
    return columns, data, ref_cycle, list(dict.fromkeys(warnings))


def meta_json(cell, path: Path) -> dict[str, Any]:
    data = getattr(cell, "data", None)
    units = getattr(cell, "cellpy_units", None)
    summary = getattr(data, "summary", None) if data is not None else None
    cycles = cycle_numbers(summary, "summary") if summary is not None else []
    times: list[Any] = []
    if summary is not None and has_column(summary, "date_time"):
        times = [json_scalar(value) for value in summary["date_time"]]
        times = [value for value in times if value is not None]
    raw_names = []
    for item in getattr(data, "raw_data_files", None) or []:
        raw_names.append(getattr(item, "name", None) or str(item))

    def number(*names: str):
        for obj in (cell, data):
            if obj is None:
                continue
            for name in names:
                value = getattr(obj, name, None)
                if not is_missing(value):
                    return json_scalar(value)
        return None

    def unit(name: str):
        return getattr(units, name, None) if units is not None else None

    meta = {
        "cell_name": getattr(cell, "cell_name", None),
        "mass": number("mass", "active_mass"),
        "mass_unit": unit("mass"),
        "area": number("active_electrode_area", "area"),
        "area_unit": unit("area"),
        "nominal_capacity": number("nominal_capacity", "nom_cap"),
        "nominal_capacity_unit": unit("nominal_capacity"),
        "instrument": getattr(cell, "tester", None) or getattr(cell, "instrument", None),
        "raw_file_names": raw_names,
        "cycles": len({cycle for cycle in cycles if cycle is not None}) or None,
        "first_test_time": times[0] if times else None,
        "last_test_time": times[-1] if times else None,
        "cellpy_version": distribution_version("cellpy"),
        "file_format": _cellpy_file_format(path),
    }
    return {key: meta[key] for key in META_KEYS}


def _cellpy_file_format(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            document = json.loads(archive.read("meta.json"))
    except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile):
        return None
    version_number = document.get("cellpy_file_version")
    return f"v{version_number}" if version_number else None


@dataclass
class ReadResult:
    """JSON for one ``read`` input."""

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
    layout: str = "columns"

    def as_dict(self) -> dict[str, Any]:
        if self.layout == "rows":
            return self._rows_dict()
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

    def _rows_dict(self) -> dict[str, Any]:
        """BatBase worker shape: string columns, a units map, and list rows."""
        payload: dict[str, Any] = {
            "test_id": self.test_id,
            "ok": self.ok,
            "error": self.error,
        }
        if not self.ok:
            payload["mtime"] = self.mtime
            return payload
        if self.what == "meta":
            payload["columns"] = []
            payload["units"] = {}
            payload["rows"] = []
            payload["meta"] = self.meta
            payload["mtime"] = self.mtime
        else:
            names = [column["name"] for column in (self.columns or [])]
            table = self.data or {}
            payload["columns"] = names
            payload["units"] = {column["name"]: column["unit"] for column in (self.columns or [])}
            payload["rows"] = [[table[name][index] for name in names] for index in range(self.rows or 0)]
            payload["mtime"] = self.mtime
            if self.truncated:
                payload["truncated"] = True
        if self.warnings:
            payload["warnings"] = self.warnings
        return payload


def _slice_columns(columns: list[dict], data: dict[str, list], indexes: list[int]) -> dict[str, list]:
    return {column["name"]: [data[column["name"]][index] for index in indexes] for column in columns}


def read_cellpy(
    path: Path,
    *,
    uri: str,
    test_id: int | None,
    what: str,
    series: tuple[str, ...] | None,
    columns: tuple[str, ...] | None,
    cycles: Callable[[int], bool] | None,
    retention_ref: int | None,
    max_rows: int | None,
    layout: str = "columns",
    load: Callable[[Path], Any] = _default_load_cellpy,
    raw_uris: tuple[str, ...] = (),
    path_map: list[tuple[str, str]] | None = None,
) -> ReadResult:
    """Read one ``.cellpy`` file. Does not write and does not call the network.

    ``layout="columns"`` is the ``--file`` / test-id JSON (``rows`` is a count).
    ``layout="rows"`` is the BatBase ``--files`` JSON (``rows`` is a list of
    lists). In that layout ``columns`` is the ``--columns`` selection, and
    ``None`` selects the summary vocabulary or every step column. ``series``
    is ignored. ``max_rows is None`` does not cap the table.

    ``raw_uris`` (optional, with ``layout="rows"``) selects one BatBase
    experiment inside a cell-level file via the same URI→compact-id match as
    checkup ``readings_tests``.
    """
    result = ReadResult(ok=True, test_id=test_id, uri=uri, what=what, path=str(path), layout=layout)
    if not path.exists():
        result.ok = False
        result.error = f"FileNotFoundError: {path} not found"
        return result
    try:
        result.size, result.mtime = file_stamp(path)
        cell = load(path)
        if what == "meta":
            result.meta = meta_json(cell, path)
            return result
        frame = _frame(cell, what)
        if raw_uris:
            if test_id is None:
                raise ProcessingError("raw_uris requires a test_id")
            frame = _slice_frame_for_uris(
                cell,
                frame,
                what,
                test_id=test_id,
                raw_uris=raw_uris,
                path_map=path_map or [],
            )
        warnings: list[str] = []
        if layout == "rows":
            built, table, ref_cycle, warnings = _batbase_table(cell, frame, what, columns, retention_ref)
            if what == "summary":
                result.retention_ref_cycle = ref_cycle
            cycle_values = table.get("cycle") or cycle_numbers(frame, what)
        elif what == "summary":
            built, table, ref_cycle, warnings = _summary_columns(cell, frame, series or DEFAULT_SERIES, retention_ref)
            if columns:
                extra_columns, extra_table, extra_warnings = _passthrough_columns(frame, columns)
                built.extend(extra_columns)
                table.update(extra_table)
                warnings.extend(extra_warnings)
            result.retention_ref_cycle = ref_cycle
            cycle_values = table.get("cycle") or cycle_numbers(frame, "summary")
        else:
            chosen = columns or _step_columns(frame)
            built, table, warnings = _passthrough_columns(frame, chosen)
            cycle_values = cycle_numbers(frame, "steps")
        indexes, truncated = _select_rows(cycle_values, cycles, max_rows)
        result.columns = built
        result.data = _slice_columns(built, table, indexes)
        result.rows = len(indexes)
        result.truncated = truncated
        result.warnings = list(dict.fromkeys(warnings))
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
