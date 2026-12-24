"""BatBase's data formats: test rows, worker JSON, and the readings POST.

- test-experiment rows: `raw_files`, `primary_cellpy_uri`;
- ``--cellpy-targets`` and ``--files`` input: parsed in
  `cellpy_connectors.batbase.worker_input` (#84); `parse_cellpy_targets`,
  `read_targets_text`, `FilesTarget` and `load_files_map` are re-exported here;
- ``read --files`` row JSON: `FilesRowsLayout`, `files_row_json`;
- ``api/test-observation/bulk/``: `readings_payload`, `BULK_ENDPOINT`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from cellpy_connectors.batbase.worker_input import FilesTarget as FilesTarget  # moved in #84; still exported here
from cellpy_connectors.batbase.worker_input import load_files_map as load_files_map
from cellpy_connectors.batbase.worker_input import parse_cellpy_targets as parse_cellpy_targets
from cellpy_connectors.batbase.worker_input import read_targets_text as read_targets_text
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_types import FrameLike, ReadingLike
from cellpy_connectors.processing.frames import column_values, cycle_numbers, cycle_source, has_column
from cellpy_connectors.processing.read import (
    ReadRequest,
    ReadResult,
    Table,
    aligned,
    cycle_first,
    raw_values,
    retention_reference,
    retention_values,
    step_columns,
    vocabulary_values,
)
from cellpy_connectors.processing.read_options import DEFAULT_SERIES, SERIES_SOURCES

DEFAULT_SOURCE = "cellpy-checkup"


BULK_ENDPOINT = "test-observation/bulk"
#: Where ``process --rpt-recipes`` posts a cell's RPT blocks (ife-bat/batbase#1514).
RPT_BULK_ENDPOINT = "rpt-result/bulk"


def _file_loader(row: dict[str, Any]) -> str:
    """The loader cellpy should use. The effective value wins; never written back."""
    return (row.get("effective_instrument_loader") or row.get("instrument_loader") or "").strip()


def raw_files(test_row: dict[str, Any]) -> tuple[list[str], str | None]:
    """URIs of the test's raw files in BatBase order, and their common loader."""
    files = _files_of_kind(test_row, "raw")
    loaders = {_file_loader(f) for f in files} - {""}
    if len(loaders) > 1:
        raise ProcessingError(f"Raw files use different loaders: {sorted(loaders)}")
    return [f["uri"].strip() for f in files], (loaders.pop() if loaders else None)


def primary_cellpy_uri(test_row: dict[str, Any]) -> str | None:
    """URI of the test's primary ``kind=cellpy`` file, or None."""
    files = _files_of_kind(test_row, "cellpy", primary=True)
    return files[0]["uri"].strip() if files else None


def _files_of_kind(test_row: dict[str, Any], kind: str, *, primary: bool = False) -> list[dict[str, Any]]:
    """The test row's files of ``kind`` with a URI (only primary ones if asked), sorted by ``order``."""
    files = [
        f
        for f in (test_row.get("files") or [])
        if isinstance(f, dict)
        and f.get("kind") == kind
        and (f.get("uri") or "").strip()
        and (f.get("is_primary") or not primary)
    ]
    return sorted(files, key=lambda f: int(f.get("order") or 0))


def readings_payload(test_id: int, readings: Iterable[ReadingLike]) -> list[dict[str, Any]]:
    """cellpy `Reading`s → items for ``test-observation/bulk``."""
    items = []
    for reading in readings:
        note = reading.note
        if reading.cycle is not None:
            note = f"cycle {reading.cycle}: {note}" if note else f"cycle {reading.cycle}"
        items.append(
            {
                "experiment": test_id,
                "name": reading.name,
                "value": reading.value,
                "unit": reading.unit,
                "text": note,
            }
        )
    return items


# -- ``read --files``: the row layout BatBase's worker parses ---------------------------------------


class FilesRowsLayout:
    """``read --files`` tables (a `TableLayout`).

    ``request.columns is None`` selects the summary vocabulary, or every step
    column. Names in ``SERIES_SOURCES`` are translated; any other name is read
    from the frame as is. ``cycle`` is first when it is in the selection, and
    ``capacity_retention`` is derived from the reference cycle.
    """

    def table(self, cell: object, frame: FrameLike, request: ReadRequest) -> Table:
        columns, data, ref_cycle, warnings = _files_table(cell, frame, request.what, request.columns, request.retention_ref)
        cycles = data.get("cycle") or cycle_numbers(frame, request.what)
        return Table(columns, data, ref_cycle if request.what == "summary" else None, cycles, warnings)


def _files_table(
    cell: object, frame: FrameLike, what: str, names: tuple[str, ...] | None, retention_ref: int | None
) -> tuple[list, dict, int | None, list[str]]:
    names = cycle_first(names if names is not None else (DEFAULT_SERIES if what == "summary" else step_columns(frame)))
    width = len(frame)
    cycles = aligned(cycle_numbers(frame, what), width)
    absolute = _discharge_absolute(frame, width)
    ref_cycle, ref_capacity, ref_warning = retention_reference(cycles, absolute, retention_ref)
    warnings = [ref_warning] if "capacity_retention" in names and ref_warning else []
    columns: list[dict[str, str | None]] = []
    data: dict[str, list] = {}
    for name in names:
        column, values, notes = _files_column(cell, frame, what, name, cycles, width)
        columns.append(column)
        warnings.extend(notes)
        if values is not None:
            data[name] = values
    if "capacity_retention" in names:
        data["capacity_retention"] = retention_values(data.get("discharge_capacity", absolute), ref_capacity)
    return columns, data, ref_cycle, list(dict.fromkeys(warnings))


def _discharge_absolute(frame: FrameLike, width: int) -> list:
    if has_column(frame, "discharge_capacity_absolute"):
        return aligned(column_values(frame, "discharge_capacity_absolute"), width)
    return [None] * width


def _files_column(
    cell: object, frame: FrameLike, what: str, name: str, cycles: list, width: int
) -> tuple[dict[str, str | None], list | None, list[str]]:
    """One column: its header, its values (``None`` for the derived retention), and warnings."""
    if name == "capacity_retention":
        return {"name": name, "unit": "%", "source": "derived"}, None, []
    if name in SERIES_SOURCES:
        unit, values, notes = vocabulary_values(cell, frame, name, cycles, width)
        source = cycle_source(frame, what) if name == "cycle" else SERIES_SOURCES[name]
    else:
        unit, values, notes = raw_values(frame, name, width)
        source = name
    return {"name": name, "unit": unit, "source": source}, values, notes


def files_row_json(result: ReadResult) -> dict[str, Any]:
    """``read --files`` JSON for one file: string columns, a units map, and list rows."""
    payload: dict[str, Any] = {"test_id": result.test_id, "ok": result.ok, "error": result.error}
    if not result.ok:
        payload["mtime"] = result.mtime
        return payload
    payload.update(_meta_payload(result) if result.what == "meta" else _table_payload(result))
    if result.warnings:
        payload["warnings"] = result.warnings
    return payload


def _meta_payload(result: ReadResult) -> dict[str, Any]:
    return {"columns": [], "units": {}, "rows": [], "meta": result.meta, "mtime": result.mtime}


def _table_payload(result: ReadResult) -> dict[str, Any]:
    columns = result.columns or []
    names = [column["name"] for column in columns]
    table = result.data or {}
    payload: dict[str, Any] = {
        "columns": names,
        "units": {column["name"]: column["unit"] for column in columns},
        "rows": [[table[name][index] for name in names] for index in range(result.rows or 0)],
        "mtime": result.mtime,
    }
    if result.truncated:
        payload["truncated"] = True
    return payload
