"""Small helpers for cellpy frames: JSON values, columns, cycles, units."""

from __future__ import annotations

import math
from typing import Any

from cellpy_connectors.processing.cellpy_types import FrameLike

#: A value as it goes into JSON.
JsonScalar = str | int | float | bool | None


def is_missing(value: object) -> bool:
    """True for ``None``, NaN, NaT and pandas ``NA``. A value that refuses comparison is not missing."""
    if value is None:
        return True
    try:
        # NaN and NaT are the only values unequal to themselves; no pandas import needed.
        unequal = value != value  # noqa: PLR0124
    except Exception:  # noqa: BLE001 - exotic objects may refuse comparison
        return False
    try:
        return bool(unequal)
    except TypeError:  # pandas NA compares to NA, which has no truth value: it is missing
        return True


def json_scalar(value: Any) -> JsonScalar:  # noqa: ANN401 - any pandas / numpy / Python scalar
    """``value`` as plain JSON: ``None`` for missing and non-finite numbers, ISO text for times.

    numpy scalars are told apart by their ``dtype.kind`` (bool, signed or
    unsigned int), so ``np.bool_`` stays a bool and ``np.uint8`` an int (#73).
    """
    if is_missing(value):
        return None
    kind = getattr(getattr(value, "dtype", None), "kind", None)
    if isinstance(value, bool) or kind == "b":
        return bool(value)
    if isinstance(value, int) or kind in ("i", "u"):
        return int(value)
    if isinstance(value, str):
        return str(value)
    text = _iso_text(value)
    if text is not None:
        return text
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return number if math.isfinite(number) else None


def _iso_text(value: object) -> str | None:
    """ISO 8601 text of a date, time or timestamp (UTC as ``Z``); ``None`` for anything else."""
    isoformat = getattr(value, "isoformat", None)
    if not callable(isoformat):
        return None
    text = str(isoformat())
    return text[:-6] + "Z" if text.endswith("+00:00") else text


def has_column(frame: FrameLike | None, name: str) -> bool:
    return name in list(getattr(frame, "columns", []))


def column_values(frame: FrameLike, name: str) -> list[JsonScalar]:
    return [json_scalar(value) for value in frame[name]]


def _cycle_column(frame: FrameLike, what: str) -> str | None:
    """Name of the cycle column in ``frame``, if any.

    cellpy v9 summaries store 1-based cycles in ``cycle_num`` and use a 0-based
    ``RangeIndex`` (#22). Prefer ``cycle_num``, then ``cycle_index`` (older
    files), then ``cycle``. Steps usually name the column ``cycle``.
    """
    names = ("cycle_num", "cycle_index", "cycle") if what == "summary" else ("cycle", "cycle_index", "cycle_num")
    for name in names:
        if has_column(frame, name):
            return name
    return None


def cycle_numbers(frame: FrameLike, what: str) -> list[JsonScalar]:
    name = _cycle_column(frame, what)
    if name is not None:
        return column_values(frame, name)
    index = getattr(frame, "index", None)
    if index is None:
        return []
    return [json_scalar(value) for value in index]


def cycle_source(frame: FrameLike, what: str) -> str:
    """Reported ``source`` for the cycle series (actual column, or index fallback)."""
    return _cycle_column(frame, what) or "index"


def cell_unit(cell: object, kind: str) -> str | None:
    units = getattr(cell, "cellpy_units", None)
    if units is None:
        return None
    charge = getattr(units, "charge", None)
    if kind == "charge":
        return charge
    if kind == "gravimetric":
        specific = getattr(units, "specific_gravimetric", None)
        return f"{charge}/{specific}" if charge and specific else None
    if kind == "areal":
        specific = getattr(units, "specific_areal", None)
        return f"{charge}/{specific}" if charge and specific else None
    return None


def positive_attr(cell: object, *names: str) -> bool:
    data = getattr(cell, "data", None)
    for obj in (cell, data):
        if obj is None:
            continue
        for name in names:
            value = getattr(obj, name, None)
            if value is None or is_missing(value):
                continue
            try:
                return float(value) > 0
            except (TypeError, ValueError):
                return False
    return False
