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

from cellpy_connectors.processing.files import distribution_version
from cellpy_connectors.processing.frames import JsonScalar, cycle_numbers, has_column, is_missing, json_scalar
from cellpy_connectors.processing.read_options import META_KEYS


def meta_json(cell: object, path: Path) -> dict[str, Any]:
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

    def number(*names: str) -> JsonScalar:
        for obj in (cell, data):
            if obj is None:
                continue
            for name in names:
                value = getattr(obj, name, None)
                if not is_missing(value):
                    return json_scalar(value)
        return None

    def unit(name: str) -> str | None:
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
