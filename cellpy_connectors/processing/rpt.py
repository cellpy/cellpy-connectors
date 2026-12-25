"""RPT blocks of a cell with the cell's age at each block (ife-bat/batbase#1514).

`rpt_payload` runs cellpy's ``cellpy.utils.rpt.rpt_values`` for the recipes a
connector passes (cellpy ``ReferencePerformanceTest`` dicts, schema 1) and
returns one dict per block, ready to post:

- ``cycle_start`` / ``cycle_end``: cellpy's cycle numbers of the block.
- ``cell_cycle``: summary rows up to the block's last cycle, counted over the
  whole file in row order (a cell-level file holds every test of the cell).
- ``cell_efc``: ``equivalent_full_cycles`` at that row, continued across
  tests (cellpy starts it from zero in each test).
- ``measured_at`` / ``seconds_from_start``: the row's ``date_time`` and its
  distance from the first ``date_time`` of the file.
- ``test``: the connector's test id for the block's cellpy ``test_id``, when
  ``readings_tests`` maps raw files to tests (cell-level files).
- ``values``: ``<role>__<variable>`` with the cell's unit.

``scope`` is ``"cell"`` with ``readings_tests`` (the file holds the cell's
history) and ``"test"`` without (one test's file; the cell age then means
"inside this test"). cellpy 2.2 / 2.3 leave the values empty when the summary
names its cycle column ``cycle_num``; they are then read from the summary here.

cellpy is imported lazily.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.slices import match_compact_test_ids

CYCLE_COLUMNS = ("cycle_index", "cycle_num", "cycle")
EFC_COLUMN = "equivalent_full_cycles"
_META_COLUMNS = {"rpt_name", "rpt_version", "rpt_block", "test_id", "cycle_start", "cycle_end"}

#: ``rpt_values(cell, recipe)`` -> a frame with one row per block (cellpy's, or a test's fake).
ValuesFn = Callable[[Any, Any], Any]


def _number(value: Any) -> float | None:  # noqa: ANN401 - a pandas scalar
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _whole(value: Any) -> int | None:  # noqa: ANN401 - a pandas scalar
    number = _number(value)
    return int(number) if number is not None and number == int(number) else None


def _default_values() -> tuple[Callable[[Mapping[str, Any]], Any], ValuesFn]:
    try:
        from cellpy.utils.rpt import ReferencePerformanceTest, rpt_values
    except ImportError as exc:  # pragma: no cover - needs an older cellpy
        raise ProcessingError("RPT results need cellpy with cellpy.utils.rpt (cellpy >= 2.2.1).") from exc
    return ReferencePerformanceTest.from_dict, rpt_values


def rpt_payload(
    cell: Any,  # noqa: ANN401 - a CellpyCell (or a fake)
    recipes: Sequence[Mapping[str, Any]],
    *,
    readings_tests: Mapping[int, Sequence[str]] | None = None,
    path_map: Sequence[tuple[str, str]] = (),
    values_fn: ValuesFn | None = None,
    recipe_fn: Callable[[Mapping[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """``{"scope", "recipes", "blocks"}`` for ``cell``; a bad recipe raises `ProcessingError`."""
    if values_fn is None or recipe_fn is None:
        default_recipe, default_values = _default_values()
        recipe_fn = recipe_fn or default_recipe
        values_fn = values_fn or default_values
    summary = getattr(getattr(cell, "data", None), "summary", None)
    ages = _ages(summary)
    tests = _tests_by_compact_id(cell, readings_tests, list(path_map))
    units = _Units(cell)
    blocks: list[dict[str, Any]] = []
    searched = []
    for document in recipes:
        name, version = str(document.get("name")), int(document.get("version") or 1)
        searched.append({"name": name, "version": version})
        try:
            frame = values_fn(cell, recipe_fn(document))
        except Exception as exc:  # cellpy's message names what is missing
            raise ProcessingError(f"RPT recipe {name} v{version}: {type(exc).__name__}: {exc}") from exc
        for row in _rows(frame):
            blocks.append(_block(row, name, version, summary, ages, tests, units))
    return {"scope": "cell" if readings_tests else "test", "recipes": searched, "blocks": blocks}


def _rows(frame: Any) -> list[dict[str, Any]]:  # noqa: ANN401 - a pandas DataFrame
    if frame is None or getattr(frame, "empty", True):
        return []
    return [dict(row) for row in frame.to_dict(orient="records")]


def _block(
    row: dict[str, Any],
    name: str,
    version: int,
    summary: Any,  # noqa: ANN401 - a pandas DataFrame
    ages: dict[tuple[int | None, int], dict[str, Any]],
    tests: dict[int, int],
    units: _Units,
) -> dict[str, Any]:
    compact = _whole(row.get("test_id"))
    cycle_end = _whole(row.get("cycle_end"))
    age = ages.get((compact, cycle_end)) or ages.get((None, cycle_end)) if cycle_end is not None else None
    values = []
    for column, value in row.items():
        if column in _META_COLUMNS or column.startswith("cycle_") or "__" not in column:
            continue
        role, variable = column.split("__", 1)
        number = _number(value)
        if number is None:
            number = _summary_value(summary, _whole(row.get(f"cycle_{role}")), compact, variable)
        values.append({"name": column, "value": number, "unit": units.of(variable)})
    return {
        "recipe": name,
        "recipe_version": version,
        "block": _whole(row.get("rpt_block")) or 0,
        "test": tests.get(compact) if compact is not None else None,
        "cycle_start": _whole(row.get("cycle_start")),
        "cycle_end": cycle_end,
        "cell_cycle": age["cell_cycle"] if age else None,
        "cell_efc": age["cell_efc"] if age else None,
        "measured_at": age["measured_at"] if age else None,
        "seconds_from_start": age["seconds_from_start"] if age else None,
        "values": values,
    }


def _cycle_column(summary: Any) -> str | None:  # noqa: ANN401 - a pandas DataFrame
    columns = list(getattr(summary, "columns", []))
    return next((name for name in CYCLE_COLUMNS if name in columns), None)


def _ages(summary: Any) -> dict[tuple[int | None, int], dict[str, Any]]:  # noqa: ANN401 - a pandas DataFrame
    """``{(compact test id, cycle): age}`` for every summary row, in file order."""
    cycle_column = _cycle_column(summary)
    if summary is None or cycle_column is None:
        return {}
    has_tests = "test_id" in summary.columns
    has_efc = EFC_COLUMN in summary.columns
    has_time = "date_time" in summary.columns
    out: dict[tuple[int | None, int], dict[str, Any]] = {}
    offset = 0.0
    previous_efc = None
    first_time = None
    for count, row in enumerate(summary.to_dict(orient="records"), start=1):
        cycle = _whole(row.get(cycle_column))
        if cycle is None:
            continue
        efc = _number(row.get(EFC_COLUMN)) if has_efc else None
        if efc is not None:
            if previous_efc is not None and efc < previous_efc:
                offset += previous_efc  # cellpy restarted the count for a new test
            previous_efc = efc
            efc += offset
        when, seconds = _time(row.get("date_time") if has_time else None, first_time)
        if first_time is None and when is not None:
            first_time, seconds = when, 0.0
        out[(_whole(row.get("test_id")) if has_tests else None, cycle)] = {
            "cell_cycle": count,
            "cell_efc": efc,
            "measured_at": when.isoformat() if when is not None else None,
            "seconds_from_start": seconds,
        }
    return out


def _time(value: Any, first: Any) -> tuple[Any, float | None]:  # noqa: ANN401 - pandas timestamps
    if value is None:
        return None, None
    try:
        import pandas as pd  # type: ignore[import-untyped]

        when = pd.Timestamp(value)
    except (TypeError, ValueError, ImportError):
        return None, None
    if pd.isna(when):
        return None, None
    seconds = (when - first).total_seconds() if first is not None else None
    return when, seconds


def _summary_value(
    summary: Any,  # noqa: ANN401
    cycle: int | None,
    compact: int | None,
    variable: str,
) -> float | None:
    """The summary value of ``variable`` on ``cycle`` (of test ``compact``), or None."""
    cycle_column = _cycle_column(summary)
    if cycle is None or cycle_column is None or variable not in summary.columns:
        return None
    mask = summary[cycle_column] == cycle
    if compact is not None and "test_id" in summary.columns:
        mask = mask & (summary["test_id"] == compact)
    picked = summary.loc[mask]
    if picked.empty:
        return None
    return _number(picked.iloc[-1][variable])


def _tests_by_compact_id(
    cell: Any,  # noqa: ANN401 - a CellpyCell (or a fake)
    readings_tests: Mapping[int, Sequence[str]] | None,
    path_map: list[tuple[str, str]],
) -> dict[int, int]:
    """cellpy compact ``test_id`` -> connector test id, from the raw files each test owns."""
    if not readings_tests:
        return {}
    raw_files = getattr(getattr(cell, "data", None), "raw_data_files", None) or []
    matched = match_compact_test_ids(raw_files, {k: tuple(v) for k, v in readings_tests.items()}, path_map)
    out: dict[int, int] = {}
    for test_id, compact_ids in matched.items():
        for compact in compact_ids:
            out.setdefault(compact, test_id)
    return out


class _Units:
    """The unit of a summary variable on this cell.

    cellpy keeps the plain summary columns (``discharge_capacity``, ``ir_charge``)
    in the file's raw units (``cell.data.raw_units``; PEC: Ah) and only the
    ``*_absolute`` / specific columns in ``cell.cellpy_units`` (mAh). RPT values
    are plain columns, so they take the raw units; ``cellpy_units`` is only the
    fallback for a cell without ``raw_units``.
    """

    def __init__(self, cell: Any) -> None:  # noqa: ANN401 - a CellpyCell (or a fake)
        units = getattr(getattr(cell, "data", None), "raw_units", None)
        if units is None:
            units = getattr(cell, "cellpy_units", None)
        self.charge = str(getattr(units, "charge", "") or "")
        self.resistance = str(getattr(units, "resistance", "") or "")
        self.voltage = str(getattr(units, "voltage", "") or "")

    def of(self, variable: str) -> str:
        if "capacity" in variable:
            if variable.endswith("_gravimetric") or variable.endswith("_areal"):
                return ""
            return self.charge
        if variable.startswith("ir_") or "resistance" in variable:
            return self.resistance
        if "potential" in variable or "voltage" in variable:
            return self.voltage
        if variable == "coulombic_efficiency":
            return "%"
        return ""
