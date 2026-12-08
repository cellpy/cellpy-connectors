"""BatBase's data formats: test rows, worker JSON, and the readings POST.

- test-experiment rows: `raw_files`, `primary_cellpy_uri`;
- ``--cellpy-targets`` (``manifest`` / ``delta`` / ``readings_tests``):
  `parse_cellpy_targets`, `read_targets_text`;
- ``--files``: `FilesTarget`, `load_files_map`, and its row JSON (`FilesRowsLayout`,
  `files_row_json`);
- ``api/test-observation/bulk/``: `readings_payload`, `BULK_ENDPOINT`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cellpy_connectors.client import JsonValue
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_types import FrameLike, ReadingLike
from cellpy_connectors.processing.frames import column_values, cycle_numbers, cycle_source, has_column
from cellpy_connectors.processing.ingest import CellpyTargetSpec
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


def _file_loader(row: dict[str, Any]) -> str:
    """The loader cellpy should use. The effective value wins; never written back."""
    return (row.get("effective_instrument_loader") or row.get("instrument_loader") or "").strip()


def raw_files(test_row: dict[str, Any]) -> tuple[list[str], str | None]:
    """URIs of the test's raw files in BatBase order, and their common loader."""
    files = [
        f
        for f in (test_row.get("files") or [])
        if isinstance(f, dict) and f.get("kind") == "raw" and (f.get("uri") or "").strip()
    ]
    files.sort(key=lambda f: int(f.get("order") or 0))
    loaders = {_file_loader(f) for f in files} - {""}
    if len(loaders) > 1:
        raise ProcessingError(f"Raw files use different loaders: {sorted(loaders)}")
    return [f["uri"].strip() for f in files], (loaders.pop() if loaders else None)


def primary_cellpy_uri(test_row: dict[str, Any]) -> str | None:
    """URI of the test's primary ``kind=cellpy`` file, or None."""
    files = [
        f
        for f in (test_row.get("files") or [])
        if isinstance(f, dict)
        and f.get("kind") == "cellpy"
        and f.get("is_primary")
        and (f.get("uri") or "").strip()
    ]
    files.sort(key=lambda f: int(f.get("order") or 0))
    return files[0]["uri"].strip() if files else None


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


def parse_cellpy_targets(text: str, test_ids: list[int]) -> dict[int, CellpyTargetSpec]:
    """JSON object of test id → target path or ingest object.

    Legacy values are a path string. Cell-level (#20 / #23 / batbase#1247) values
    are objects: ``{target, mode, existing?, delta?, manifest?}`` where
    ``delta`` / ``manifest`` are lists of raw stamps or uri strings. Manifest
    covers create/rebuild across a multi-test cell; delta is the append set.
    """
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--cellpy-targets is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("--cellpy-targets must be a JSON object")
    allowed = set(test_ids)
    found: dict[int, CellpyTargetSpec] = {}
    seen: dict[str, int] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or re.fullmatch(r"[0-9]+", key) is None:
            raise ValueError(f"target key {key!r} is not an integer")
        test_id = int(key)
        if test_id not in allowed:
            raise ValueError(f"target id {test_id} is not in TEST_IDS")
        spec = _parse_one_target(test_id, value)
        previous = seen.get(spec.target)
        if previous is not None:
            raise ValueError(f"duplicate target {spec.target!r}")
        seen[spec.target] = test_id
        found[test_id] = spec
    return found


def _uris_from_stamp_list(test_id: int, field: str, value: JsonValue) -> tuple[str, ...]:
    """Parse ``delta`` / ``manifest`` lists of uri strings or stamp objects."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"target for {test_id}: {field} must be a list")
    uris: list[str] = []
    for item in value:
        if isinstance(item, str):
            uris.append(item)
        elif isinstance(item, dict) and item.get("uri"):
            uris.append(str(item["uri"]))
        else:
            raise ValueError(f"target for {test_id}: {field} items need a uri")
    return tuple(uris)


def _parse_readings_tests(test_id: int, value: JsonValue) -> dict[int, tuple[str, ...]] | None:
    """Parse ``readings_tests`` mapping ``{exp_id: [raw_uri, ...]}`` (batbase#1259)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id}: readings_tests must be an object")
    out: dict[int, tuple[str, ...]] = {}
    for key, raw_uris in value.items():
        if not isinstance(key, str) or re.fullmatch(r"[0-9]+", key) is None:
            raise ValueError(f"target for {test_id}: readings_tests key {key!r} is not an integer")
        if not isinstance(raw_uris, list) or not all(isinstance(u, str) and u.strip() for u in raw_uris):
            raise ValueError(f"target for {test_id}: readings_tests[{key!r}] must be a list of URIs")
        out[int(key)] = tuple(u.strip() for u in raw_uris)
    return out


def _parse_one_target(test_id: int, value: JsonValue) -> CellpyTargetSpec:
    if isinstance(value, str):
        target = value.strip()
        if not target:
            raise ValueError(f"target for {test_id} must be a path")
        if not target.lower().endswith(".cellpy"):
            raise ValueError(f"target for {test_id} does not end in .cellpy")
        return CellpyTargetSpec(target=target)
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id} must be a path or object")
    raw_target = value.get("target")
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise ValueError(f"target for {test_id} must include a path string 'target'")
    target = raw_target.strip()
    if not target.lower().endswith(".cellpy"):
        raise ValueError(f"target for {test_id} does not end in .cellpy")
    mode = value.get("mode")
    if mode is not None and mode not in ("create", "append", "rebuild", "skip"):
        raise ValueError(f"target for {test_id} has unknown mode {mode!r}")
    existing = value.get("existing")
    if existing is not None and not isinstance(existing, str):
        raise ValueError(f"target for {test_id}: existing must be a path string or null")
    return CellpyTargetSpec(
        target=target,
        mode=mode,
        existing=existing.strip() if isinstance(existing, str) and existing.strip() else None,
        delta_uris=_uris_from_stamp_list(test_id, "delta", value.get("delta")),
        manifest_uris=_uris_from_stamp_list(test_id, "manifest", value.get("manifest")),
        readings_tests=_parse_readings_tests(test_id, value.get("readings_tests")),
    )


def read_targets_text(spec: str) -> str:
    """File contents for ``--cellpy-targets``, or stdin when ``spec`` is ``-``."""
    if spec == "-":
        import sys

        return sys.stdin.read()
    try:
        return Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--cellpy-targets is unreadable: {exc}") from exc


@dataclass(frozen=True)
class FilesTarget:
    """One ``--files`` entry: local ``.cellpy`` path plus optional owner raw URIs."""

    test_id: int
    path: Path
    raw_uris: tuple[str, ...] = ()


def load_files_map(spec: str) -> tuple[FilesTarget, ...]:
    """Read ``--files``: test id → local ``.cellpy`` path (and optional raw URIs).

    Values may be a path string (legacy) or an object
    ``{"path": "...", "raw_uris": ["uri", ...]}``. When ``raw_uris`` is set,
    ``read`` reuses the checkup URI→compact-id match and returns only that
    experiment's summary/steps rows from a cell-level file. Keys stay in file
    order. The path map is not required for basename matching.
    """
    try:
        text = Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--files is unreadable: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--files is not a JSON object: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("--files must be a JSON object of test id to path")
    items: list[FilesTarget] = []
    for key, value in payload.items():
        if not isinstance(key, str) or not key.isdigit():
            raise ValueError(f"--files key {key!r} is not an integer test id")
        test_id = int(key)
        if isinstance(value, str):
            if not value.strip():
                raise ValueError(f"--files value for {key} must be a path")
            items.append(FilesTarget(test_id=test_id, path=Path(value)))
            continue
        if not isinstance(value, dict):
            raise ValueError(f"--files value for {key} must be a path or object")
        raw_path = value.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"--files value for {key} must include a path string 'path'")
        raw_uris = value.get("raw_uris")
        if raw_uris is None:
            uris: tuple[str, ...] = ()
        elif not isinstance(raw_uris, list) or not all(
            isinstance(u, str) and u.strip() for u in raw_uris
        ):
            raise ValueError(f"--files value for {key}: raw_uris must be a list of URIs")
        else:
            uris = tuple(u.strip() for u in raw_uris)
        items.append(FilesTarget(test_id=test_id, path=Path(raw_path), raw_uris=uris))
    return tuple(items)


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
    if names is None:
        names = DEFAULT_SERIES if what == "summary" else step_columns(frame)
    names = cycle_first(names)
    width = len(frame)
    cycles = aligned(cycle_numbers(frame, what), width)
    if has_column(frame, "discharge_capacity_absolute"):
        absolute = aligned(column_values(frame, "discharge_capacity_absolute"), width)
    else:
        absolute = [None] * width
    ref_cycle, ref_capacity, ref_warning = retention_reference(cycles, absolute, retention_ref)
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
            unit, values, notes = vocabulary_values(cell, frame, name, cycles, width)
            source = cycle_source(frame, what) if name == "cycle" else SERIES_SOURCES[name]
        else:
            unit, values, notes = raw_values(frame, name, width)
            source = name
        warnings.extend(notes)
        columns.append({"name": name, "unit": unit, "source": source})
        data[name] = values
    if any(column["name"] == "capacity_retention" for column in columns):
        data["capacity_retention"] = retention_values(data.get("discharge_capacity", absolute), ref_capacity)
    return columns, data, ref_cycle, list(dict.fromkeys(warnings))


def files_row_json(result: ReadResult) -> dict[str, Any]:
    """``read --files`` JSON for one file: string columns, a units map, and list rows."""
    payload: dict[str, Any] = {
        "test_id": result.test_id,
        "ok": result.ok,
        "error": result.error,
    }
    if not result.ok:
        payload["mtime"] = result.mtime
        return payload
    if result.what == "meta":
        payload["columns"] = []
        payload["units"] = {}
        payload["rows"] = []
        payload["meta"] = result.meta
        payload["mtime"] = result.mtime
    else:
        names = [column["name"] for column in (result.columns or [])]
        table = result.data or {}
        payload["columns"] = names
        payload["units"] = {column["name"]: column["unit"] for column in (result.columns or [])}
        payload["rows"] = [[table[name][index] for name in names] for index in range(result.rows or 0)]
        payload["mtime"] = result.mtime
        if result.truncated:
            payload["truncated"] = True
    if result.warnings:
        payload["warnings"] = result.warnings
    return payload
