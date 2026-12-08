"""The ``meta`` answer of ``read``: what a ``.cellpy`` file says about its cell.

`meta_json` gives the `META_KEYS` (cell name, mass, area, nominal capacity and
their units, instrument, raw file names, cycle count, first / last test time,
cellpy version, file format). Moved out of `cellpy_connectors.processing.read`
in #62; that module still exports it.
"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

from cellpy_connectors.processing.cellpy_types import FrameLike
from cellpy_connectors.processing.files import distribution_version
from cellpy_connectors.processing.frames import JsonScalar, cycle_numbers, has_column, is_missing, json_scalar
from cellpy_connectors.processing.read_options import META_KEYS


def meta_json(cell: object, path: Path) -> dict[str, Any]:
    """The `META_KEYS` of ``cell`` (a ``.cellpy`` file at ``path``), in that order."""
    data = getattr(cell, "data", None)
    units = getattr(cell, "cellpy_units", None)
    summary = getattr(data, "summary", None)
    times = _test_times(summary)
    holders = (cell, data)
    meta = {
        "cell_name": getattr(cell, "cell_name", None),
        "mass": _first_number(holders, "mass", "active_mass"),
        "mass_unit": getattr(units, "mass", None),
        "area": _first_number(holders, "active_electrode_area", "area"),
        "area_unit": getattr(units, "area", None),
        "nominal_capacity": _first_number(holders, "nominal_capacity", "nom_cap"),
        "nominal_capacity_unit": getattr(units, "nominal_capacity", None),
        "instrument": getattr(cell, "tester", None) or getattr(cell, "instrument", None),
        "raw_file_names": _raw_file_names(data),
        "cycles": _cycle_count(summary),
        "first_test_time": times[0] if times else None,
        "last_test_time": times[-1] if times else None,
        "cellpy_version": distribution_version("cellpy"),
        "file_format": _cellpy_file_format(path),
    }
    return {key: meta[key] for key in META_KEYS}


def _first_number(holders: tuple[object, ...], *names: str) -> JsonScalar:
    """The first non-missing ``name`` on the first holder that has one (the cell, then its data)."""
    for holder in holders:
        for name in names:
            value = getattr(holder, name, None)
            if not is_missing(value):
                return json_scalar(value)
    return None


def _test_times(summary: FrameLike | None) -> list[JsonScalar]:
    """The summary's ``date_time`` values, missing ones dropped."""
    if summary is None or not has_column(summary, "date_time"):
        return []
    return [time for time in (json_scalar(value) for value in summary["date_time"]) if time is not None]


def _raw_file_names(data: object) -> list[str]:
    return [getattr(item, "name", None) or str(item) for item in getattr(data, "raw_data_files", None) or []]


def _cycle_count(summary: FrameLike | None) -> int | None:
    """How many distinct cycles the summary has; ``None`` for none."""
    cycles = cycle_numbers(summary, "summary") if summary is not None else []
    return len({cycle for cycle in cycles if cycle is not None}) or None


def _cellpy_file_format(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            document = json.loads(archive.read("meta.json"))
    except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile):
        return None
    version_number = document.get("cellpy_file_version")
    return f"v{version_number}" if version_number else None
